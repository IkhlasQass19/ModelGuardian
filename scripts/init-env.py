"""Generate local Compose credentials alongside this checkout."""

import base64
import os
import secrets
from pathlib import Path


def main():
    root = Path(__file__).resolve().parents[1]
    template = (root / ".env.example").read_text()
    keys = (
        "POSTGRES_PASSWORD", "GUARDIAN_DB_PASSWORD", "MLFLOW_DB_PASSWORD",
        "AIRFLOW_DB_PASSWORD", "OPERATOR_TOKEN", "AUTOMATION_TOKEN",
        "GRAFANA_PASSWORD", "AIRFLOW_PASSWORD", "AIRFLOW_WEBSERVER_SECRET_KEY",
    )
    values = {name: secrets.token_hex(32) for name in keys}
    values["AIRFLOW_FERNET_KEY"] = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode()
    lines = []
    for line in template.splitlines():
        name, _, _value = line.partition("=")
        lines.append(f"{name}={values[name]}" if name in values else line)
    try:
        fd = os.open(root / ".env", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        print("Existing .env retained.")
        return
    with os.fdopen(fd, "w") as output:
        output.write("\n".join(lines) + "\n")
    print("Created .env with local credentials.")


if __name__ == "__main__":
    main()
