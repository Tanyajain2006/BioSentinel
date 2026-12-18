from pathlib import Path
from unittest import result

from app.services.pkg_dataset import inspect_table


DATA_DIR = Path("data/pkg")

for entity_file in sorted(DATA_DIR.glob("*.tsv.gz")):
    if entity_file.name.endswith(".tsv.gz"):
        result = inspect_table(entity_file)
        print(result, "\n")