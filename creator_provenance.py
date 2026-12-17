"""A local release workflow around the Veilmark CLI."""
import argparse
import json
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4
from zipfile import BadZipFile

from PIL import Image, ImageDraw, ImageFont, ImageOps

from provenance_case import NAMESPACE, authenticate, build_case, check_case, digest, sign, write_json

IMAGES = {".png", ".jpg", ".jpeg"}
APPLE_FONT = Path("/System/Library/Fonts/Hiragino Sans GB.ttc")
ENGINE = "veilmark"


def run(*command, capture=False):
    return subprocess.run(command, check=True, text=True, capture_output=capture).stdout


def visible_layer(size, label, font_path):
    width, height = size
    fontsize = max(8, round(min(width / 8, height / 5.5)))
    while True:
        font = ImageFont.truetype(str(font_path) if font_path else "DejaVuSans.ttf", fontsize)
        left, top, right, bottom = font.getbbox(label, stroke_width=2)
        if right - left < width * .74 or fontsize == 8:
            break
        fontsize = max(8, fontsize * 4 // 5)
    stamp = Image.new("RGBA", (right - left + 10, bottom - top + 10))
    ImageDraw.Draw(stamp).text((5 - left, 5 - top), label, font=font,
                               fill=(255, 255, 255, 57), stroke_width=2,
                               stroke_fill=(20, 27, 38, 65))
    stamp = stamp.rotate(26, expand=True, resample=Image.Resampling.BICUBIC)
    canvas = Image.new("RGBA", size)
    canvas.alpha_composite(stamp, ((width - stamp.width) // 2, (height - stamp.height) // 2))
    return canvas


def add_visible(source, target, label, font_path):
    if source.suffix.lower() in IMAGES:
        with Image.open(source) as opened:
            image = ImageOps.exif_transpose(opened).convert("RGBA")
        if image.getchannel("A").getextrema() != (255, 255):
            raise ValueError("Export a flattened image with an opaque background first")
        image.alpha_composite(visible_layer(image.size, label, font_path))
        image.convert("RGB").save(target, quality=96)
        return

    stream = json.loads(run("ffprobe", "-v", "error", "-select_streams", "v:0",
                            "-show_streams", "-of", "json", str(source), capture=True))["streams"][0]
    if stream.get("color_transfer") in {"smpte2084", "arib-std-b67"}:
        raise ValueError("Export an SDR video for visible watermarking")
    width, height = stream["width"], stream["height"]
    for side in stream.get("side_data_list", []):
        if int(side.get("rotation", 0)) % 180 == 90:
            width, height = height, width
            break
    overlay = target.parent / "overlay.png"
    visible_layer((width, height), label, font_path).save(overlay)
    run("ffmpeg", "-nostdin", "-v", "error", "-i", str(source), "-i", str(overlay),
        "-filter_complex", "[0:v:0][1:v:0]overlay=eof_action=repeat[v]", "-map", "[v]",
        "-map", "0:a?", "-c:v", "libx264", "-crf", "17", "-pix_fmt", "yuv420p",
        "-c:a", "copy", str(target))


def backend_report(media, scratch):
    report_path = scratch / "verify.json"
    result = subprocess.run([ENGINE, "verify", str(media), "--report", str(report_path)],
                            text=True, capture_output=True)
    # Veilmark 3–6 are detection outcomes. Internal, input and cancellation errors are not.
    if result.returncode not in (0, 3, 4, 5, 6) or not report_path.is_file():
        raise ValueError(result.stderr.strip() or "Veilmark did not produce a verification report")
    report = json.loads(report_path.read_text(encoding="utf-8"))
    report["veilmark_exit"] = result.returncode
    report["source"] = media.name
    if result.returncode != 0 or report.get("status") != "payload-recovered":
        report["authentic"] = False
    return report


def seal(source, root, label, font_path, already_visible, signing_key=None):
    extension = source.suffix.lower()
    if extension not in IMAGES | {".mp4"}:
        raise ValueError(f"Unsupported media format: {source}")
    release_id = uuid4().hex
    final = root / release_id
    source_hash = digest(source)
    kind = "video" if extension == ".mp4" else "image"
    mode = ("--mode", "robust") if kind == "video" else ("--strength", "robust")
    with tempfile.TemporaryDirectory(prefix=".sealing-", dir=root) as temp:
        work = Path(temp)
        incoming = source
        if not already_visible:
            incoming = work / ("visible" + extension)
            add_visible(source, incoming, label, font_path)

        package = work / "package"
        package.mkdir()
        output = package / source.name
        run(ENGINE, "watermark", kind, str(incoming), "-o", str(output),
            *mode, "--text", release_id)
        report = backend_report(output, work)
        if (report.get("authentic") is not True or not report.get("watermark_id")
                or (report.get("payload") or {}).get("text") != release_id):
            raise ValueError(f"Output failed signature or release ID validation: {report.get('status')}")
        if digest(source) != source_hash:
            raise ValueError("Input changed during sealing")
        record = {
            "schema": 1, "release_id": release_id, "watermark_id": report["watermark_id"],
            "created_utc": datetime.now(timezone.utc).isoformat(), "label": label,
            "media": output.name, "sha256": digest(output), "source_sha256": source_hash,
            "issuer_key_id": report["verification"]["issuer_key_id"],
        }
        if signing_key:
            record["signature_namespace"] = NAMESPACE
        write_json(package / "release.json", record)
        if signing_key:
            sign(package / "release.json", signing_key)
        write_json(package / "verification.json", report)
        package.rename(final)
    return final


def inspect_media(media, record):
    with tempfile.TemporaryDirectory(prefix="creator-verify-") as temp:
        report = backend_report(media, Path(temp))
    if record is not None:
        report["release_id_matches"] = (
            report.get("watermark_id") == record["watermark_id"]
            and (report.get("payload") or {}).get("text") == record["release_id"]
            and (report.get("verification") or {}).get("issuer_key_id") == record["issuer_key_id"]
        )
        report["exact_file_matches"] = digest(media) == record["sha256"]
    return report


def verify(media, record_path, public):
    if public and not record_path:
        raise ValueError("--public-key requires --record")
    record = authenticate(record_path, public) if record_path else None
    report = inspect_media(media, record)
    report["record_signature_verified"] = bool(public)
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0 if report.get("authentic") is True and report.get("release_id_matches", True) else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    sealing = commands.add_parser("seal", help="seal a batch of release files")
    sealing.add_argument("inputs", type=Path, nargs="+")
    sealing.add_argument("--out", type=Path, required=True)
    sealing.add_argument("--label", required=True)
    sealing.add_argument("--font", type=Path, default=APPLE_FONT if APPLE_FONT.is_file() else None)
    sealing.add_argument("--already-visible", action="store_true",
                         help="use the visible branding already rendered by your editor")
    sealing.add_argument("--signing-key", type=Path)
    checking = commands.add_parser("verify", help="validate a file and optionally match a release record")
    checking.add_argument("input", type=Path)
    checking.add_argument("--record", type=Path)
    checking.add_argument("--public-key", type=Path)
    case = commands.add_parser("case", help="prepare an offline review, including inconclusive results")
    case.add_argument("input", type=Path)
    case.add_argument("--original", type=Path, required=True)
    case.add_argument("--record", type=Path, required=True)
    case.add_argument("--public-key", type=Path, required=True)
    case.add_argument("--out", type=Path, required=True)
    case.add_argument("--source-url")
    case.add_argument("--candidate-url")
    case.add_argument("--signing-key", type=Path, help="sign the review using the release key")
    case.add_argument("--recipient-file", type=Path, help="encrypt for one age hybrid public key")
    review = commands.add_parser("check-case", help="verify a signed case offline, without Veilmark")
    review.add_argument("input", type=Path)
    review.add_argument("--public-key", type=Path, required=True)
    review.add_argument("--identity", type=Path, help="local age identity for an encrypted case")
    review.add_argument("--out", type=Path, help="where to place a successfully verified decrypted case")
    args = parser.parse_args()
    try:
        if args.command == "verify":
            return verify(args.input.resolve(), args.record, args.public_key)
        if args.command == "case":
            build_case(args, inspect_media)
            return 0
        if args.command == "check-case":
            print(json.dumps(check_case(args.input, args.public_key, args.identity, args.out),
                             indent=2, ensure_ascii=False))
            return 0
        if not args.label.strip() or len(args.label) > 60 or any(c in args.label for c in "\r\n"):
            raise ValueError("Label must contain 1–60 characters on one line")
        root = args.out.resolve()
        root.mkdir(parents=True, exist_ok=True)
        failed = False
        for source in args.inputs:
            try:
                print(seal(source.resolve(strict=True), root, args.label, args.font, args.already_visible, args.signing_key))
            except (OSError, ValueError, subprocess.CalledProcessError) as exc:
                print(f"{source}: {exc}", file=sys.stderr)
                failed = True
        return int(failed)
    except (OSError, ValueError, KeyError, BadZipFile, subprocess.CalledProcessError) as exc:
        print(exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
