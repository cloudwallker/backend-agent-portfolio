import tempfile
import unittest
from pathlib import Path

from app import create_app


class DispatchManifestTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.client = create_app(Path(tmp.name)/"dispatch.sqlite", seed=False).test_client()
        self.plan = {"station":"南城","day":"2026-11-07","filename":"dispatch.csv",
                     "expected_version":0,"csv":"parcel_id\nA\nB\n"}

    def post(self, **fields):
        return self.client.post("/api/manifests", json={**self.plan,**fields})

    def test_independent_scopes_and_empty_declared_plan(self):
        first = self.post().get_json()
        empty = self.post(station="松山湖",csv="parcel_id\n").get_json()
        tomorrow = self.post(day="2026-11-08").get_json()
        self.assertEqual((first["version"],empty["version"],tomorrow["version"]), (1,1,1))
        self.assertEqual(len({first["id"],empty["id"],tomorrow["id"]}),3)
        result = self.client.post(f"/api/manifests/{empty['id']}/checks",json={}).get_json()
        self.assertEqual(result["counts"], {"planned":0,"local":0,"other_station":0,"missing":0,"unexpected":0})
        self.assertEqual(result["rows"],[])

    def test_csv_normalization_keeps_provenance_and_idempotent_retries(self):
        original = self.post().get_json()
        renamed = self.post(csv="\ufeffparcel_id\r\nA\r\nB\r\n",filename="new.csv")
        self.assertEqual((renamed.status_code,renamed.get_json()),(200,original))
        noop = self.post(expected_version=1)
        self.assertEqual((noop.status_code,noop.get_json()),(200,original))
        corrected = self.post(expected_version=1,csv="parcel_id\nA\nB\nC\n")
        self.assertEqual(corrected.status_code,201)
        self.assertEqual(self.post(expected_version=1).get_json(),original)
        self.assertEqual(self.post(expected_version=1,csv="parcel_id\nX\n").status_code,409)
        self.assertEqual(self.post(expected_version=7).status_code,409)
        self.assertEqual(len(self.client.get("/api/manifests").get_json()["manifests"]),2)

    def test_invalid_full_version_is_atomic(self):
        for invalid in ({"csv":"bad\n"}, {"csv":"parcel_id\nA\nA\n"}, {"day":"2026-02-30"},
                        {"expected_version":True}, {"station":"bad\nsite"}, {"csv":"parcel_id\nA,2\n"}):
            with self.subTest(invalid=invalid):
                self.assertEqual(self.post(**invalid).status_code,400)
        self.assertEqual(self.client.get("/api/manifests").get_json()["manifests"],[])
