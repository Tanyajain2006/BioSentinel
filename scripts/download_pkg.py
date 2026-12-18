from __future__ import annotations

import argparse
import gzip
import hashlib
import time
from pathlib import Path

import requests


PROJECT_ROOT = Path(__file__).resolve().parents[1]
OUTPUT_DIR = PROJECT_ROOT / "data" / "pkg"

# URLs selected from the PKG25S4 entries.
DATASETS = {
    "entities": {
        "filename": "BioEntities.tsv.gz",
        "url": (
            "https://download.scidb.cn/download?fileId=ef2ccca61d30eb8eeff98f3581307d9e&path=/V3/PKG25S4/TSV/C21_BioEntities.tsv.gz&shortLink=eQjUfa&fileName=C21_BioEntities.tsv.gz"
        ),
    },
    "relationships": {
        "filename": "BioEntity_Relationships.tsv.gz",
        "url": (
            "https://download.scidb.cn/download?fileId=80d6c0d836620275643d78998bcec667&path=/V3/PKG25S4/TSV/C22_Bioentity_Relationships.tsv.gz&shortLink=eQjUfa&fileName=C22_Bioentity_Relationships.tsv.gz"
        ),
    },
    "descriptions": {
        "filename": "Descriptors.tsv.gz",
        "url": (
            "https://download.scidb.cn/download?fileId=b9f352c3a9db56dd2cf3719f63b74773&path=/V3/PKG25S4/TSV/B01_Descriptor.tsv.gz&fileName=B01_Descriptor.tsv.gz"
        ),
    },
    "unresolved_ids": {
        "filename": "Unresolved_Entities_IDs.tsv.gz",
        "url": (
            "https://download.scidb.cn/download?fileId=05dfa2b587bd2c4b457a249bdf498ca0&path=/V3/PKG25S4/TSV/A07_SupplMeshList.tsv.gz&fileName=A07_SupplMeshList.tsv.gz"
        ),
    },
    "clinical_trials": {
        "filename": "Clinical_Trials.tsv.gz",
        "url": (
            "https://download.scidb.cn/download?fileId=043bc87c73e9e008563794381331ced0&path=/V3/PKG25S4/TSV/C11_ClinicalTrials.tsv.gz&fileName=C11_ClinicalTrials.tsv.gz"
        ),
    },
    "linked_clinical_trials_with_bioentities": {
        "filename": "Linked_Clinical_Trials_with_BioEntities.tsv.gz",
        "url": (
            "https://download.scidb.cn/download?fileId=c3125493d73c81569b003f778320303c&path=/V3/PKG25S4/TSV/C13_Link_ClinicalTrials_BioEntities.tsv.gz&fileName=C13_Link_ClinicalTrials_BioEntities.tsv.gz"
        ),
    },
}


def verify_gzip_header(path: Path) -> None:
    """Check that the downloaded file is readable as a gzip TSV."""
    with gzip.open(path, "rt", encoding="utf-8-sig", newline="") as file:
        header = file.readline().rstrip("\r\n")

    if not header:
        raise ValueError(f"{path.name} has an empty TSV header.")

    columns = header.split("\t")
    if len(columns) < 2:
        raise ValueError(f"{path.name} does not appear to contain a multi-column TSV.")

    if len(columns) != len(set(columns)):
        raise ValueError(f"{path.name} has duplicate column names.")

    print(f"Header verified: {path.name} ({len(columns)} columns)")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _parse_total_size(response: requests.Response, existing_bytes: int) -> int | None:
    content_range = response.headers.get("Content-Range")
    if content_range and "/" in content_range:
        total_str = content_range.rsplit("/", 1)[1].strip()
        if total_str.isdigit():
            return int(total_str)

    content_length = response.headers.get("Content-Length")
    if content_length and content_length.isdigit():
        length = int(content_length)
        return existing_bytes + length if response.status_code == 206 else length

    return None


def download_dataset(key: str, max_retries: int = 10, skip_existing: bool = False) -> None:
    dataset = DATASETS[key]
    filename = dataset["filename"]
    url = dataset["url"]

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    destination = OUTPUT_DIR / filename
    partial = OUTPUT_DIR / f"{filename}.part"

    if destination.exists():
        if skip_existing:
            print(f"Skipping existing file: {destination}")
            return
        raise FileExistsError(
            f"{destination} already exists. "
            "Move it elsewhere, remove it, or pass --skip-existing."
        )

    for attempt in range(1, max_retries + 1):
        existing_bytes = partial.stat().st_size if partial.exists() else 0
        headers = {"User-Agent": "Mozilla/5.0"}
        if existing_bytes > 0:
            headers["Range"] = f"bytes={existing_bytes}-"

        try:
            with requests.get(
                url,
                headers=headers,
                stream=True,
                timeout=(20, 60),
                allow_redirects=True,
            ) as response:
                if response.status_code == 416:
                    # Range not satisfiable: either already complete or stale .part
                    total = _parse_total_size(response, existing_bytes)
                    if total is not None and existing_bytes == total:
                        break
                    partial.unlink(missing_ok=True)
                    continue

                response.raise_for_status()

                if existing_bytes > 0 and response.status_code == 206:
                    mode = "ab"
                    downloaded = existing_bytes
                else:
                    # Server ignored Range or starting fresh
                    mode = "wb"
                    downloaded = 0

                expected_total = _parse_total_size(response, downloaded)

                with partial.open(mode) as output:
                    for chunk in response.iter_content(chunk_size=1024 * 1024):
                        if not chunk:
                            continue
                        output.write(chunk)
                        downloaded += len(chunk)

                if expected_total is not None and downloaded < expected_total:
                    raise requests.exceptions.ChunkedEncodingError(
                        f"Incomplete stream: got {downloaded:,} of {expected_total:,} bytes"
                    )

                break  # Download completed cleanly

        except (requests.exceptions.RequestException, OSError) as exc:
            saved_now = partial.stat().st_size if partial.exists() else 0
            if attempt == max_retries:
                raise RuntimeError(
                    f"Failed to download {filename} after {max_retries} attempts "
                    f"({saved_now:,} bytes saved in {partial.name})."
                ) from exc

            wait_s = min(5 * attempt, 30)
            print(
                f"Attempt {attempt}/{max_retries} interrupted at {saved_now:,} bytes "
                f"({type(exc).__name__}). Retrying in {wait_s}s..."
            )
            time.sleep(wait_s)

    # Validate the completed file; only delete .part if content itself is invalid.
    try:
        total_bytes = partial.stat().st_size if partial.exists() else 0
        if total_bytes == 0:
            raise ValueError(f"{filename} downloaded as an empty file.")

        with partial.open("rb") as downloaded_file:
            magic_bytes = downloaded_file.read(2)

        if magic_bytes != b"\x1f\x8b":
            raise ValueError(
                f"{filename} does not have a gzip signature. "
                "The download URL may have returned an HTML error or rate-limit page."
            )

        verify_gzip_header(partial)
        file_hash = sha256_file(partial)
        partial.replace(destination)

        print(f"Saved: {destination}")
        print(f"Compressed bytes: {total_bytes:,}")
        print(f"SHA-256: {file_hash}")
    except Exception:
        partial.unlink(missing_ok=True)
        raise


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Download selected PKG25S4 TSV tables."
    )
    parser.add_argument(
        "--tables",
        nargs="+",
        choices=sorted(DATASETS.keys()),
        default=list(DATASETS.keys()),
        help="Tables to download. Defaults to all entries in DATASETS.",
    )
    parser.add_argument(
        "--skip_existing",
        action="store_true",
        help="Skip tables whose destination file already exists.",
    )
    args = parser.parse_args()

    for key in DATASETS.keys():
        print(f"\nDownloading dataset table: {key}")
        download_dataset(key, skip_existing=args.skip_existing)


if __name__ == "__main__":
    main()
