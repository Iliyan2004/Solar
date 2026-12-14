"""Semantic segmentation of large PV arrays (proposal 5.5): ResNet-50 U-Net, encoder pretrained on SSL4EO-S12 Sentinel-2 (MoCo, Wang et al. 2023).

* Encoder weights: torchgeo `resnet50_sentinel2_all_moco` (13 bands). Our composite has 10 bands (no B01, B09, B10); the first convolution
  keeps the pretrained filters of those 10 bands. Input scaling follows the pretraining (DN / 10000).
* S2+S1 variant: 4 Sentinel-1 channels (VV/VH asc/desc, dB scaled) appended to the first convolution with zero-initialised filters, so
  training starts from the S2 model and radar can only add.
* Labels: OSM PV outlines rasterised at 10 m (pixel = PV if >= 30 % covered). Patches 64 x 64 px; blocks split train/val/test with the
  same 1 km hash as every other model. Loss: BCE + Dice; AdamW; mixed precision on the GPU.
* Metrics on test blocks: pixel IoU / F1 / precision / recall, and object-level recall and precision for arrays >= 400 m2
  (an array is found if >= 1 predicted pixel overlaps it; a predicted blob is correct if it touches any traced array).
"""

from __future__ import annotations

import hashlib
import json
import logging
import time

import numpy as np
import pandas as pd
import rasterio
import shapely
import torch
import torch.nn as nn
from rasterio.features import rasterize
from scipy import ndimage

from thesis.study import OUT

log = logging.getLogger("seg")
DIR = OUT / "seg"
DIR.mkdir(parents=True, exist_ok=True)
DEV = "cuda" if torch.cuda.is_available() else "cpu"
KEEP = [1, 2, 3, 4, 5, 6, 7, 8, 11, 12]          # indices of B02..B8A, B11, B12 in the 13-band order B01..B12 (B8A at 8)
PATCH = 64


def _split(bx, by):
    return {0: "train", 1: "train", 2: "train", 3: "val", 4: "test"}[int(hashlib.sha1(f"{bx}_{by}".encode()).hexdigest(), 16) % 5]


def load_data(q: str = "2025Q4"):
    with rasterio.open(OUT / "s2" / f"s2_{q}.tif") as s:
        x = s.read().astype("float32") / 10000.0
        tr, shape = s.transform, (s.height, s.width)
    s1p = OUT / "s1" / f"s1_{q}.tif"
    with rasterio.open(s1p) as s:
        r = s.read().astype("float32") / 100.0
    r[r <= -327] = np.nan
    r = np.nan_to_num((r + 25.0) / 25.0, nan=0.0)                       # ~[-25,0] dB -> [0,1]
    pv = pd.read_parquet(OUT / "pv_outlines.parquet")
    geoms = shapely.from_wkb(pv.wkb)
    fine = rasterize(((g, 1) for g in geoms), out_shape=(shape[0] * 5, shape[1] * 5),
                     transform=rasterio.Affine(tr.a / 5, 0, tr.c, 0, tr.e / 5, tr.f), dtype="uint8")
    cover = fine.reshape(shape[0], 5, shape[1], 5).mean((1, 3))
    y = (cover >= 0.3).astype("float32")
    big = [g for g, a in zip(geoms, pv.area) if a >= 400]
    big_id = rasterize(((g, i + 1) for i, g in enumerate(big)), out_shape=shape, transform=tr, all_touched=True, dtype="int32")
    return x, r, y, big_id, tr


def patches(shape, tr):
    H, W = shape
    out = {"train": [], "val": [], "test": []}
    for j in range(0, H - PATCH + 1, PATCH // 2):
        for i in range(0, W - PATCH + 1, PATCH // 2):
            cx, cy = tr.c + (i + PATCH / 2) * tr.a, tr.f + (j + PATCH / 2) * tr.e
            out[_split(int(cx // 1000), int(cy // 1000))].append((j, i))
    return out


class Net(nn.Module):
    def __init__(self, in_ch: int, sd: dict):
        super().__init__()
        import segmentation_models_pytorch as smp
        self.m = smp.Unet("resnet50", encoder_weights=None, in_channels=in_ch, classes=1)
        enc = {k: v for k, v in sd.items() if not k.startswith("fc.")}
        w = enc.pop("conv1.weight")[:, KEEP]                            # (64, 10, 7, 7)
        if in_ch > 10:
            w = torch.cat([w, torch.zeros(64, in_ch - 10, 7, 7)], 1)
        enc["conv1.weight"] = w
        missing, unexpected = nn.Module.load_state_dict(self.m.encoder, enc, strict=False)
        log.info("encoder loaded: missing %d unexpected %d", len(missing), len(unexpected))

    def forward(self, x):
        return self.m(x)


def dice_bce(logits, y):
    bce = nn.functional.binary_cross_entropy_with_logits(logits, y, pos_weight=torch.tensor(4.0, device=y.device))
    p = torch.sigmoid(logits)
    dice = 1 - (2 * (p * y).sum() + 1) / (p.sum() + y.sum() + 1)
    return bce + dice


def train_eval(use_s1: bool, epochs: int = 25, seed: int = 0) -> dict:
    torch.manual_seed(seed); np.random.seed(seed)
    x, r, y, big_id, tr = load_data()
    X = np.concatenate([x, r], 0) if use_s1 else x
    P = patches(y.shape, tr)
    sd = torch.load(DIR / "resnet50_s2_moco.pth", map_location="cpu", weights_only=True)
    net = Net(X.shape[0], sd).to(DEV)
    opt = torch.optim.AdamW(net.parameters(), lr=3e-4, weight_decay=1e-4)
    scaler = torch.amp.GradScaler(enabled=DEV == "cuda")
    # oversample patches containing PV
    tr_p = P["train"]
    has = np.array([y[j:j + PATCH, i:i + PATCH].sum() > 0 for j, i in tr_p])
    w = np.where(has, 4.0, 1.0); w /= w.sum()
    Xt, Yt = torch.from_numpy(X), torch.from_numpy(y)

    def batch(ix):
        xb = torch.stack([Xt[:, j:j + PATCH, i:i + PATCH] for j, i in ix]); yb = torch.stack([Yt[j:j + PATCH, i:i + PATCH] for j, i in ix])[:, None]
        if np.random.rand() < 0.5: xb, yb = xb.flip(-1), yb.flip(-1)
        if np.random.rand() < 0.5: xb, yb = xb.flip(-2), yb.flip(-2)
        return xb.to(DEV), yb.to(DEV)
    steps = max(len(tr_p) // 16, 50)
    best, best_state = -1, None
    t0 = time.time()
    for ep in range(epochs):
        net.train()
        for _ in range(steps):
            ix = [tr_p[k] for k in np.random.choice(len(tr_p), 16, p=w)]
            xb, yb = batch(ix)
            with torch.autocast(DEV, dtype=torch.float16, enabled=DEV == "cuda"):
                loss = dice_bce(net(xb), yb)
            opt.zero_grad(); scaler.scale(loss).backward(); scaler.step(opt); scaler.update()
        f1 = evaluate(net, X, y, P["val"])["pixel_f1"]
        if f1 > best:
            best, best_state = f1, {k: v.detach().clone() for k, v in net.state_dict().items()}
        log.info("s1=%s ep %d val pixel F1 %.3f (%.0fs)", use_s1, ep, f1, time.time() - t0)
    net.load_state_dict(best_state)
    res = evaluate(net, X, y, P["test"], big_id=big_id, full=True)
    res.update({"use_s1": use_s1, "epochs": epochs, "best_val_pixel_f1": best, "n_train_patches": len(tr_p), "train_seconds": round(time.time() - t0)})
    return res


@torch.no_grad()
def predict(net, X, coords):
    net.eval()
    H, W = X.shape[1:]
    prob = np.zeros((H, W), "float32"); cnt = np.zeros((H, W), "float32")
    Xt = torch.from_numpy(X)
    for k in range(0, len(coords), 64):
        ix = coords[k:k + 64]
        xb = torch.stack([Xt[:, j:j + PATCH, i:i + PATCH] for j, i in ix]).to(DEV)
        with torch.autocast(DEV, dtype=torch.float16, enabled=DEV == "cuda"):
            p = torch.sigmoid(net(xb)).float().cpu().numpy()[:, 0]
        for (j, i), pp in zip(ix, p):
            prob[j:j + PATCH, i:i + PATCH] += pp; cnt[j:j + PATCH, i:i + PATCH] += 1
    return np.divide(prob, cnt, out=np.zeros_like(prob), where=cnt > 0), cnt > 0


def evaluate(net, X, y, coords, big_id=None, full=False, thr=0.5) -> dict:
    prob, cov = predict(net, X, coords)
    pr, gt = (prob >= thr) & cov, (y > 0) & cov
    tp, fp, fn = (pr & gt).sum(), (pr & ~gt).sum(), (~pr & gt).sum()
    out = {"pixel_iou": float(tp / max(tp + fp + fn, 1)), "pixel_f1": float(2 * tp / max(2 * tp + fp + fn, 1)),
           "pixel_precision": float(tp / max(tp + fp, 1)), "pixel_recall": float(tp / max(tp + fn, 1))}
    if full and big_id is not None:
        ids = np.unique(big_id[cov & (big_id > 0)])
        found = np.unique(big_id[pr & (big_id > 0)])
        out["object_recall_ge400m2"] = float(np.isin(ids, found).mean()) if len(ids) else None
        out["n_test_arrays_ge400m2"] = int(len(ids))
        blobs, nb = ndimage.label(pr)
        if nb:
            hit = np.unique(blobs[pr & gt]); out["object_precision"] = float(len(hit[hit > 0]) / nb); out["n_pred_blobs"] = int(nb)
    return out


def run(epochs: int = 25) -> dict:
    res = {"S2": train_eval(False, epochs), "S2S1": train_eval(True, epochs),
           "encoder": "torchgeo resnet50_sentinel2_all_moco (SSL4EO-S12 MoCo), 10 of 13 input bands kept", "patch_px": PATCH}
    (DIR / "seg.json").write_text(json.dumps(res, indent=1))
    return res


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    print(json.dumps(run(), indent=1))
