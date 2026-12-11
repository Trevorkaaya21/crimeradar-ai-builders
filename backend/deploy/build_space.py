"""Bundle the backend, a data snapshot and the trained model into a Hugging Face Space, and upload it.

    .venv/bin/python backend/deploy/build_space.py                 # build the bundle only
    .venv/bin/hf auth login                                        # once, in your own terminal
    .venv/bin/python backend/deploy/build_space.py --upload --space <your-hf-name>/crimeradar-api

The bundle (data/space-bundle/, git-ignored) holds only public data: the city's open crime data,
OpenStreetMap and official hazard layers, and the classifier trained on public FEMA alerts. No .env,
tokens or personal data are copied. Run `make refresh` and the backend build scripts first for fresh data.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
BUNDLE = REPO / "data" / "space-bundle"
APP_EXPORTS = ["incidents.parquet", "analysis_window.parquet"]
BACKEND_DATA = ["safe_places.parquet", "parking.parquet", "hazard_zones.parquet", "hazard_zone_footprints.parquet",
                "sources.json", "cell_hazard_exposure.parquet", "cell_terrain.parquet", "alerts_snapshot.json",
                "outlook_snapshot.json"]
MODEL = REPO / "backend" / "ml" / "hazard" / "output" / "hazard_model.joblib"
SKIP_PARTS = {"__pycache__", ".pytest_cache", "tests", "eval", "routing", "output"}


def tracked_backend_files() -> list[Path]:
    """The backend, plus the data team's pipeline so the Space can refresh the crime data daily."""
    out = subprocess.run(["git", "ls-files", "backend", "pipeline", "transform", "requirements.txt"], cwd=REPO,
                         capture_output=True, text=True, check=True)
    files = [REPO / f for f in out.stdout.split()]
    return [f for f in files if f.exists() and not (SKIP_PARTS & set(f.relative_to(REPO).parts))
            or f.relative_to(REPO).parts[0] == "transform"]


def build() -> Path:
    if BUNDLE.exists():
        shutil.rmtree(BUNDLE)
    (BUNDLE / "data" / "exports" / "app").mkdir(parents=True)
    (BUNDLE / "data" / "backend").mkdir(parents=True)
    (BUNDLE / "data" / "models").mkdir(parents=True)
    for f in tracked_backend_files():
        dest = BUNDLE / f.relative_to(REPO)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(f, dest)
    missing = []
    for name in APP_EXPORTS:
        src = REPO / "data" / "exports" / "app" / name
        (shutil.copy2(src, BUNDLE / "data" / "exports" / "app" / name) if src.exists() else missing.append(str(src)))
    for name in BACKEND_DATA:
        src = REPO / "data" / "backend" / name
        if src.exists():
            shutil.copy2(src, BUNDLE / "data" / "backend" / name)
        elif not name.endswith("_snapshot.json"):
            missing.append(str(src))
    if MODEL.exists():
        shutil.copy2(MODEL, BUNDLE / "data" / "models" / MODEL.name)
    else:
        print(f"note: {MODEL} not found; /api/hazard will answer 503 in the Space", file=sys.stderr)
    if missing:
        raise SystemExit("Missing data files (run `make refresh` and the backend build scripts):\n  " + "\n  ".join(missing))
    shutil.copy2(Path(__file__).with_name("Dockerfile"), BUNDLE / "Dockerfile")
    as_of = data_as_of()
    readme = Path(__file__).with_name("SPACE_README.md").read_text().replace("{DATA_AS_OF}", as_of)
    (BUNDLE / "README.md").write_text(readme)
    size = sum(f.stat().st_size for f in BUNDLE.rglob("*") if f.is_file()) / 1e6
    print(f"Bundle ready: {BUNDLE} ({size:.0f} MB, data as of {as_of})")
    return BUNDLE


def data_as_of() -> str:
    import duckdb
    path = REPO / "data" / "exports" / "app" / "analysis_window.parquet"
    try:
        return str(duckdb.connect().execute(f"select data_as_of::date from read_parquet('{path}')").fetchone()[0])
    except Exception:  # noqa: BLE001 - only for the README line
        return "unknown"


def upload(space: str, private: bool) -> None:
    from huggingface_hub import HfApi
    api = HfApi()
    try:
        who = api.whoami()["name"]
    except Exception:  # noqa: BLE001
        raise SystemExit("Not signed in: run `.venv/bin/hf auth login` in your own terminal first.") from None
    api.create_repo(space, repo_type="space", space_sdk="docker", private=private, exist_ok=True)
    api.upload_folder(folder_path=str(BUNDLE), repo_id=space, repo_type="space",
                      commit_message="Deploy CrimeRadar API", delete_patterns=["*"])
    owner, name = space.split("/", 1)
    print(f"Uploaded as {who}. Space: https://huggingface.co/spaces/{space}")
    print(f"API (after the build finishes, ~5 min): https://{owner.lower()}-{name.lower().replace('_', '-')}.hf.space/docs")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--upload", action="store_true", help="upload the bundle to the Space")
    p.add_argument("--space", default=None, help="<hf-user>/<space-name>, for example myuser/crimeradar-api")
    p.add_argument("--private", action="store_true", help="create the Space as private")
    args = p.parse_args()
    build()
    if args.upload:
        if not args.space or "/" not in args.space:
            raise SystemExit("--space must look like <hf-user>/<space-name>")
        upload(args.space, args.private)


if __name__ == "__main__":
    main()
