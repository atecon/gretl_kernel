"""End-to-end test: drive the gretl kernel over the real Jupyter wire protocol."""

import base64
import io
import os
import queue
import re
import tempfile

from jupyter_client.manager import KernelManager
from PIL import Image as PILImage


def run_cell(kc, code, timeout=60):
    """Execute code and collect the resulting IOPub messages."""
    msg_id = kc.execute(code)
    stdout, results, errors, images, image_metadata = [], [], [], [], []
    status = None

    # Collect the shell reply.
    while True:
        try:
            reply = kc.get_shell_msg(timeout=timeout)
        except queue.Empty:
            raise AssertionError(f"shell reply timeout for: {code!r}")
        if reply["parent_header"].get("msg_id") == msg_id:
            status = reply["content"]["status"]
            break

    # Drain IOPub until we see idle for our request.
    while True:
        try:
            msg = kc.get_iopub_msg(timeout=timeout)
        except queue.Empty:
            break
        if msg["parent_header"].get("msg_id") != msg_id:
            continue
        mtype = msg["msg_type"]
        content = msg["content"]
        if mtype == "stream":
            stdout.append(content["text"])
        elif mtype in ("execute_result", "display_data"):
            data = content["data"]
            if "image/png" in data or "image/svg+xml" in data:
                images.append(data)
                image_metadata.append(content.get("metadata", {}))
            if "text/plain" in data:
                results.append(data["text/plain"])
        elif mtype == "error":
            errors.append((content["ename"], content["evalue"]))
        elif mtype == "status" and content["execution_state"] == "idle":
            break

    return {
        "status": status,
        "stdout": "".join(stdout),
        "results": results,
        "errors": errors,
        "images": images,
        "image_metadata": image_metadata,
    }


def main():
    km = KernelManager(kernel_name="gretl")
    km.start_kernel()
    kc = km.client()
    kc.start_channels()
    try:
        kc.wait_for_ready(timeout=90)
        print("kernel ready\n")

        info = kc.kernel_info(reply=True) if hasattr(kc, "kernel_info") else None

        passed = failed = 0

        def check(label, ok, detail=""):
            nonlocal passed, failed
            if ok:
                passed += 1
                print(f"  PASS  {label}")
            else:
                failed += 1
                print(f"  FAIL  {label}  {detail}")

        print("--- 1. basic execution + output ---")
        r = run_cell(kc, "scalar a = 7\nprint a")
        text = r["stdout"] + " ".join(r["results"])
        check("status ok", r["status"] == "ok", r)
        check("prints 7", "7.0000000" in text, text)

        print("--- 2. state persists to a new cell ---")
        r = run_cell(kc, "print a")
        text = r["stdout"] + " ".join(r["results"])
        check("a still = 7", "7.0000000" in text, text)

        print("--- 3. multi-line loop block ---")
        r = run_cell(kc, "loop i=1..3\nprint i\nendloop")
        text = r["stdout"] + " ".join(r["results"])
        check("loop ran 3x", text.count("i =") == 3, text)

        print("--- 4. function definition + call ---")
        r = run_cell(
            kc,
            "function scalar sq(scalar z)\n  return z*z\nend function\nprint sq(6)",
        )
        text = r["stdout"] + " ".join(r["results"])
        check("sq(6)=36", "36" in text, text)

        print("--- 5. syntax error -> Jupyter error ---")
        r = run_cell(kc, "this is @@@ not valid hansl")
        check("status error", r["status"] == "error", r["status"])
        check("error emitted", len(r["errors"]) > 0, r["errors"])
        if r["errors"]:
            check(
                "ename is HanslSyntaxError",
                r["errors"][0][0] == "HanslSyntaxError",
                r["errors"][0],
            )

        print("--- 6. session survives the error ---")
        r = run_cell(kc, "print a")
        text = r["stdout"] + " ".join(r["results"])
        check("a still = 7 after error", "7.0000000" in text, text)

        print("--- 7. undefined symbol -> HanslNameError ---")
        r = run_cell(kc, "print nosuchvar")
        check("status error", r["status"] == "error", r["status"])
        if r["errors"]:
            check(
                "ename is HanslNameError",
                r["errors"][0][0] == "HanslNameError",
                r["errors"][0],
            )

        print("--- 8. session survives again ---")
        r = run_cell(kc, "print a")
        text = r["stdout"] + " ".join(r["results"])
        check("a still = 7", "7.0000000" in text, text)

        print("--- 9. real estimation (OLS on built-in data) ---")
        r = run_cell(
            kc,
            "nulldata 60\nseries x = normal()\nseries y = 2*x + normal()\nols y const x",
        )
        text = r["stdout"] + " ".join(r["results"])
        check("OLS ran", "coefficient" in text or "R-squared" in text, text[:300])

        print("--- 10. inline plot -> display_data image ---")
        r = run_cell(
            kc,
            "nulldata 40\nseries x = normal()\nseries y = 2*x + normal()\n"
            'gnuplot y x --output="scatter.png"',
        )
        check("image displayed", len(r["images"]) > 0, f"images={len(r['images'])}")

        print("--- 11. bare gnuplot (no --output, no %plot yet) -> svg @ 480x300 by default ---")
        r = run_cell(
            kc,
            "nulldata 40\nseries x = normal()\nseries y = 2*x + normal()\n"
            "gnuplot y x --with-lines",
        )
        check("bare gnuplot image displayed", len(r["images"]) > 0, f"images={len(r['images'])}")
        svg_text = next(
            (d["image/svg+xml"] for d in r["images"] if "image/svg+xml" in d), None
        )
        check("default format is svg", svg_text is not None, r["images"])
        svg_text = "".join(svg_text) if isinstance(svg_text, list) else svg_text or ""
        check(
            "default size is 480x300",
            re.search(r'viewBox="0 0 480 300"', svg_text) is not None,
            svg_text[:300],
        )

        print("--- 12. bare freq (no --plot, no %plot yet) -> svg by default ---")
        r = run_cell(kc, "nulldata 60\nseries x = normal()\nfreq x")
        check(
            "bare freq is svg by default",
            any("image/svg+xml" in d for d in r["images"]),
            r["images"],
        )

        print("--- 13. explicit --plot=none suppresses the plot ---")
        r = run_cell(kc, "nulldata 60\nseries x = normal()\nfreq x --plot=none")
        check("no image with --plot=none", len(r["images"]) == 0, f"images={len(r['images'])}")
        check("no error with --plot=none", not r["errors"], r["errors"])

        print("--- 14. %plot --format=png -w/-h renders PNG at the true native resolution ---")
        # A deliberately non-aspect-preserving size (default box is 480x300)
        # so a metadata-only/stretched fix could not accidentally pass this.
        # --format=png is explicit since svg is now the default format.
        run_cell(kc, "%plot --format=png -w 400 -h 700")
        r = run_cell(
            kc,
            "nulldata 40\nseries x = normal()\nseries y = 2*x + normal()\n"
            "gnuplot y x --with-lines",
        )
        png_bytes = base64.b64decode(r["images"][0]["image/png"])
        actual_size = PILImage.open(io.BytesIO(png_bytes)).size
        check("png natively rendered at 400x700", actual_size == (400, 700), actual_size)

        print("--- 15. %plot --format=svg renders SVG at the true native resolution ---")
        run_cell(kc, "%plot --format=svg -w 200 -h 500")
        r = run_cell(kc, "nulldata 60\nseries x = normal()\nfreq x")
        check("svg produced", any("image/svg+xml" in d for d in r["images"]), r["images"])
        svg_text = next(
            (d["image/svg+xml"] for d in r["images"] if "image/svg+xml" in d), ""
        )
        svg_text = "".join(svg_text) if isinstance(svg_text, list) else svg_text
        check(
            "svg viewBox natively 200x500",
            re.search(r'viewBox="0 0 200 500"', svg_text) is not None,
            svg_text[:300],
        )
        check(
            "svg root tag natively sized",
            re.search(r'<svg[^>]*width="200"[^>]*height="500"', svg_text, re.S)
            is not None,
            svg_text[:300],
        )
        check(
            "sized svg has opaque white background, not transparent",
            re.search(r'<rect x="0" y="0"[^/]*fill="white"', svg_text) is not None,
            svg_text[:400],
        )

        print("--- 16. plain (non-sized) svg also gets a white background ---")
        r = run_cell(kc, "nulldata 40\nseries x = normal()\nseries y = 2*x + normal()\n"
                         'gnuplot y x --with-lines --output="plain.svg"')
        svg_text = next(
            (d["image/svg+xml"] for d in r["images"] if "image/svg+xml" in d), ""
        )
        svg_text = "".join(svg_text) if isinstance(svg_text, list) else svg_text
        check(
            "plain svg has opaque white background, not transparent",
            re.search(r'<rect x="0" y="0"[^/]*fill="white"', svg_text) is not None,
            svg_text[:400],
        )

        print("--- 17. %plot reset (format only) -> back to png at the default 480x300 ---")
        run_cell(kc, "%plot --format=png")
        r = run_cell(
            kc,
            "nulldata 40\nseries x = normal()\nseries y = 2*x + normal()\n"
            "gnuplot y x --with-lines",
        )
        png_bytes = base64.b64decode(r["images"][0]["image/png"])
        actual_size = PILImage.open(io.BytesIO(png_bytes)).size
        check(
            "reset to png uses the default 480x300, not a stale -w/-h",
            actual_size == (480, 300),
            actual_size,
        )

        print("--- 18. %restart wipes session state ---")
        run_cell(kc, "scalar rr = 999")
        run_cell(kc, "%restart")
        r = run_cell(kc, "print rr")
        check("rr undefined after %restart", r["status"] == "error", r)

        print("--- 19. session works normally again after %restart ---")
        r = run_cell(kc, "scalar rr2 = 111\nprint rr2")
        text = r["stdout"] + " ".join(r["results"])
        check("new session usable", "111.0000" in text, text)

        print("--- 20. %run publishes a script's text output, not just its plot ---")
        fd, path = tempfile.mkstemp(suffix=".inp", prefix="e2e_run_")
        try:
            with os.fdopen(fd, "w") as fh:
                fh.write(
                    "nulldata 40\nseries x = normal()\nseries y = 2*x + normal()\n"
                    "ols y const x\ngnuplot y x --with-lines\n"
                )
            r = run_cell(kc, f"%run {path}")
            text = r["stdout"] + " ".join(r["results"])
            # "const" is the literal hansl regressor name, so this check
            # is locale-independent (unlike the OLS table's other labels).
            check("%run shows OLS text", "const" in text and len(text) > 100, text[:300])
            check("%run still shows the plot", len(r["images"]) > 0, r["images"])
        finally:
            os.unlink(path)

        print("--- 21. %run of a failing script reports status=error ---")
        fd, path = tempfile.mkstemp(suffix=".inp", prefix="e2e_run_err_")
        try:
            with os.fdopen(fd, "w") as fh:
                fh.write("print nosuchvar_from_run\n")
            r = run_cell(kc, f"%run {path}")
            check("%run error status", r["status"] == "error", r)
        finally:
            os.unlink(path)

        print("--- 22. no desync after all of the above ---")
        r = run_cell(kc, "scalar zz = 12345\nprint zz")
        text = r["stdout"] + " ".join(r["results"])
        check("fresh value correct", "12345" in text, text)

        print(f"\n=== {passed} passed, {failed} failed ===")
        return 0 if failed == 0 else 1
    finally:
        kc.stop_channels()
        km.shutdown_kernel(now=True)


if __name__ == "__main__":
    raise SystemExit(main())
