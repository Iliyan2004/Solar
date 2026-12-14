import json, logging, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from geospatial.acquisition.regions import REGIONS, region_polygon
from geospatial.detection.sentinel2 import composite
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
r = REGIONS["islamabad"]; p = region_polygon(r, Path("C:/sgai/data"))
meta = composite((72.965, 33.645, 73.18, 33.75), Path("C:/sgai/data/s2/islamabad_2025q4_median.tif"))
Path("C:/sgai/data/s2/islamabad_2025q4_median.json").write_text(json.dumps(meta, indent=1))
print(json.dumps({k: v for k, v in meta.items() if k != "scene_ids"}))
