"""Exercise the application side of a TLS-terminating gateway using actual Waitress processes."""
import sys
import tempfile
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request

from runtime import HTTP, ROOT, free_port, request, running


def check_service(project, hostname, config, readiness):
    port = free_port()
    command = [sys.executable, "-m", "waitress", f"--listen=127.0.0.1:{port}",
               "--url-scheme=https", "--call", "app:create_app"]
    headers = {"Host": hostname, "Origin": "https://" + hostname}
    with running(command, ROOT / project, port, readiness, config) as base:
        request(base, readiness, headers=headers)
        unknown = Request(base + readiness, headers={"Host": "unconfigured.example.org"})
        try:
            with HTTP.open(unknown, timeout=5):
                raise AssertionError("Unconfigured host was accepted")
        except HTTPError as error:
            with error:
                assert error.code == 400, error.code
        if project == "policy-atlas":
            path = "/api/documents"
            data = {"title": "出差凭证交接", "body": "交接时附上差旅制度的版本和引用条款。"}
        else:
            path = "/api/imports"
            sample = request(base, "/api/samples", headers=headers)
            data = {"filename": "station-scans.csv", "csv": sample["stations_csv"]}
        request(base, path, data, {**headers, "Origin": "https://unconfigured.example.org"}, expected=(400,))
        # A 201 proves the rejected request never created the document or import.
        receipt = request(base, path, data, headers, expected=(201,))
        assert receipt["id"] > 0
    print(f"PASS {project}: HTTPS origin accepted, unknown host and cross-origin write rejected.")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="portfolio-gateway-") as directory:
        data_dir = Path(directory)
        check_service("policy-atlas", "policy.example.org", {
            "POLICY_TRUSTED_HOSTS": "127.0.0.1,policy.example.org",
            "POLICY_ATLAS_DB": str(data_dir / "policy.sqlite"),
        }, "/api/config")
        check_service("parcel-warehouse", "parcels.example.org", {
            "PARCEL_TRUSTED_HOSTS": "127.0.0.1,parcels.example.org",
            "PARCEL_DB": str(data_dir / "parcels.sqlite"), "PARCEL_SEED": "0",
        }, "/readyz")
