"""Exercise the actual configured model with one synthetic question and a new DB."""
import argparse
import json
import os
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

from runtime import ROOT, HTTP, free_port, request, running


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--conflict", action="store_true", help="添加一条互相冲突的北京额度再提问")
    parser.add_argument("--output", type=Path, help="将通过校验的真实模型运行快照保存为 JSON")
    args = parser.parse_args()
    if not (os.environ.get("POLICY_MODEL_BASE") and os.environ.get("POLICY_MODEL_NAME")):
        raise SystemExit("请先设置 POLICY_MODEL_BASE 和 POLICY_MODEL_NAME。")
    port = free_port()
    question = "北京出差住宿每晚能报销多少钱？"
    with tempfile.TemporaryDirectory() as tmp, running(
        [os.getenv("POLICY_PYTHON", sys.executable), "app.py", "--port", str(port)],
        ROOT / "policy-atlas", port, "/api/config", {"POLICY_ATLAS_DB": str(Path(tmp) / "model.db")}
    ) as base:
        if args.conflict:
            request(base, "/api/documents", {"title": "北京补充细则（演示）",
                                           "body": "北京出差住宿每人每晚报销上限为580元。"})
        query = urllib.request.Request(base + "/api/runs", json.dumps(
            {"question": question, "mode": "model"}).encode(), {"Content-Type": "application/json"})
        try:
            timeout = 6 * int(os.getenv("POLICY_MODEL_TIMEOUT", "60")) + 15
            response = HTTP.open(query, timeout=timeout)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            result = json.load(response)
        print(json.dumps({"model": os.environ["POLICY_MODEL_NAME"],
                          **{key: result.get(key) for key in ("mode", "status", "answer", "trace")}},
                         ensure_ascii=True, indent=2))
        assert result["mode"] == "model" and result["status"] == ("conflict" if args.conflict else "answered")
        assert any("650元" in r["text"] for r in result["citations"])
        if args.conflict:
            assert any("580元" in r["text"] for r in result["citations"])
        assert result["trace"][-1]["tool"] == "finish"
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
