"""MLflow pyfunc loader for the JSON serving artifact."""

import json
from pathlib import Path

from guardian.workload import predict


class BatchPredictor:
    def __init__(self, model):
        self.model = model

    def predict(self, model_input):
        # A nullable dataframe numerically encodes missing values as NaN.
        normalized = model_input.astype(object).where(model_input.notna(), None)
        return [predict(self.model, row) for row in normalized.to_dict(orient="records")]


def _load_pyfunc(data_path):
    with Path(data_path).open(encoding="utf-8") as stream:
        return BatchPredictor(json.load(stream))
