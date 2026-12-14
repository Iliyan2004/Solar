"""TerraMind feature maps for the study grid (proposal 5.5). Runs in the SEPARATE environment C:\\sgai\\tm (terratorch), so the main
environment's CUDA PyTorch is never touched. Output: a token-grid feature map (D x H/16 x W/16) per variant, averaged over overlapping
224-px windows; thesis.foundation aggregates it per building in the main environment.

    C:\\sgai\\tm\\python.exe thesis\\terramind_embed.py <s2.tif> <s1.tif> <out_dir> [tiny|small|base]

Inputs follow TerraMind's pretraining: raw L2A DN and S1 RTC dB, standardised with the published pretraining statistics. Our composite
has 10 of the 12 S2L2A bands (no B01 coastal, no B09 water vapour); the patch embedding keeps only the matching band weights
(terratorch `bands=` subset selection).
"""

import sys
from pathlib import Path

import numpy as np
import rasterio
import torch

S2_MEAN = {"COASTAL_AEROSOL": 1390.458, "BLUE": 1503.317, "GREEN": 1718.197, "RED": 1853.910, "RED_EDGE_1": 2199.100, "RED_EDGE_2": 2779.975,
           "RED_EDGE_3": 2987.011, "NIR_BROAD": 3083.234, "NIR_NARROW": 3132.220, "WATER_VAPOR": 3162.988, "SWIR_1": 2424.884, "SWIR_2": 1857.648}
S2_STD = {"COASTAL_AEROSOL": 2106.761, "BLUE": 2141.107, "GREEN": 2038.973, "RED": 2134.138, "RED_EDGE_1": 2085.321, "RED_EDGE_2": 1889.926,
          "RED_EDGE_3": 1820.257, "NIR_BROAD": 1871.918, "NIR_NARROW": 1753.829, "WATER_VAPOR": 1797.379, "SWIR_1": 1434.261, "SWIR_2": 1334.311}
S1_MEAN, S1_STD = [-10.93, -17.329], [4.391, 4.459]
OUR_S2 = ["BLUE", "GREEN", "RED", "RED_EDGE_1", "RED_EDGE_2", "RED_EDGE_3", "NIR_BROAD", "NIR_NARROW", "SWIR_1", "SWIR_2"]   # B02..B8A, B11, B12
WIN, STRIDE, P = 224, 112, 16


def main(s2p: str, s1p: str, out: str, size: str = "small") -> None:
    from terratorch.registry import BACKBONE_REGISTRY
    dev = "cuda" if torch.cuda.is_available() else "cpu"
    out = Path(out); out.mkdir(parents=True, exist_ok=True)
    with rasterio.open(s2p) as s:
        s2 = s.read().astype("float32")
    with rasterio.open(s1p) as s:
        s1 = s.read([1, 2]).astype("float32") / 100.0                                   # VV_asc, VH_asc in dB
    s1[s1 <= -327] = np.nan
    valid = s2[2] > 0
    s2n = np.stack([(s2[i] - S2_MEAN[b]) / S2_STD[b] for i, b in enumerate(OUR_S2)])
    s2n[:, ~valid] = 0
    s1n = np.stack([(s1[i] - S1_MEAN[i]) / S1_STD[i] for i in range(2)])
    s1n = np.nan_to_num(s1n, nan=0.0)
    C, H, W = s2n.shape
    Hp, Wp = int(np.ceil(H / P)), int(np.ceil(W / P))
    for variant, mods in (("S2", ["S2L2A"]), ("S2S1", ["S2L2A", "S1RTC"])):
        bands = {"S2L2A": OUR_S2}
        if "S1RTC" in mods:
            bands["S1RTC"] = ["VV", "VH"]
        model = BACKBONE_REGISTRY.build(f"terratorch_terramind_v1_{size}", modalities=mods, pretrained=True, bands=bands, merge_method="mean").to(dev).eval()
        feat = None; cnt = np.zeros((Hp, Wp), "float32")
        ys = list(range(0, max(H - WIN, 0) + 1, STRIDE)) + ([H - WIN] if (H - WIN) % STRIDE else [])
        xs = list(range(0, max(W - WIN, 0) + 1, STRIDE)) + ([W - WIN] if (W - WIN) % STRIDE else [])
        with torch.no_grad():
            for y0 in ys:
                batch, pos = [], []
                for x0 in xs:
                    batch.append(x0); pos.append((y0, x0))
                for k in range(0, len(pos), 8):
                    pp = pos[k:k + 8]
                    inp = {"S2L2A": torch.from_numpy(np.stack([s2n[:, y:y + WIN, x:x + WIN] for y, x in pp])).to(dev)}
                    if "S1RTC" in mods:
                        inp["S1RTC"] = torch.from_numpy(np.stack([s1n[:, y:y + WIN, x:x + WIN] for y, x in pp])).to(dev)
                    with torch.autocast(dev, dtype=torch.float16, enabled=dev == "cuda"):
                        o = model(inp)[-1].float()                                       # (B, L, D), L = (WIN/P)^2 image tokens
                    o = o[:, -(WIN // P) ** 2:].reshape(len(pp), WIN // P, WIN // P, -1).cpu().numpy()
                    if feat is None:
                        feat = np.zeros((o.shape[-1], Hp, Wp), "float32")
                    for (y, x), t in zip(pp, o):
                        ty, tx = y // P, x // P
                        hh, ww = min(WIN // P, Hp - ty), min(WIN // P, Wp - tx)
                        feat[:, ty:ty + hh, tx:tx + ww] += t[:hh, :ww].transpose(2, 0, 1)
                        cnt[ty:ty + hh, tx:tx + ww] += 1
        feat /= np.maximum(cnt, 1)[None]
        np.save(out / f"terramind_{size}_{variant}.npy", feat.astype("float16"))
        print(variant, feat.shape, flush=True)
        del model
        torch.cuda.empty_cache()


if __name__ == "__main__":
    main(*sys.argv[1:4], *(sys.argv[4:5] or ["small"]))
