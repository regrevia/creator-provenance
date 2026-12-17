"""Offline release signatures and human-review exhibits."""
import base64
import hashlib
import html
import io
import json
import shutil
import subprocess
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from PIL import Image, ImageOps

NAMESPACE = "creator-provenance.release.v1"
CASE_NAMESPACE = "creator-provenance.review.v1"
EXHIBITS = ("release.json", "release.json.sig", "review.html", "review.json")
MEMBERS = (*EXHIBITS, "SHA256SUMS", "SHA256SUMS.sig")
MAX_PACKAGE = 8 * 1024 * 1024


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def sign(record, key, namespace=NAMESPACE):
    subprocess.run(["ssh-keygen", "-Y", "sign", "-n", namespace, "-f", str(key.resolve()),
                    str(record.resolve())], check=True)
    verified_bytes(record, Path(str(key) + ".pub"), namespace)


def verified_bytes(record, public, namespace):
    signature = record.with_name(record.name + ".sig")
    data = record.read_bytes()
    if public or signature.exists():
        if not public:
            raise ValueError("Signed record requires --public-key from a trusted source")
        fields = public.read_text().strip().split()
        if len(fields) < 2 or fields[0] != "ssh-ed25519":
            raise ValueError("Expected a dedicated Ed25519 public key")
        with tempfile.TemporaryDirectory() as tmp:
            allowed = Path(tmp) / "allowed"
            allowed.write_text(f"creator ssh-ed25519 {fields[1]}\n")
            subprocess.run(["ssh-keygen", "-Y", "verify", "-n", namespace, "-I", "creator",
                            "-f", str(allowed), "-s", str(signature.resolve())],
                           input=data, stdout=subprocess.DEVNULL, check=True)
    return data


def authenticate(record, public):
    result = json.loads(verified_bytes(record, public, NAMESPACE))
    if not isinstance(result, dict) or result.get("schema") != 1:
        raise ValueError("Unsupported release record")
    if public and result.get("signature_namespace") != NAMESPACE:
        raise ValueError("Unexpected release signature namespace")
    if not public and "signature_namespace" in result:
        raise ValueError("Expected a signed record")
    return result


def checksums(folder, names):
    return "".join(f"{digest(folder / name)}  {name}\n" for name in names).encode("ascii")


def verify_bundle(folder, public):
    if not public:
        raise ValueError("Supply an independently trusted public key")
    if {p.name for p in folder.iterdir()} != set(MEMBERS) or any(
            p.is_symlink() or not p.is_file() for p in folder.iterdir()):
        raise ValueError("Expected exactly six regular files in the signed case")
    manifest = verified_bytes(folder / "SHA256SUMS", public, CASE_NAMESPACE)
    if manifest != checksums(folder, EXHIBITS):
        raise ValueError("Case contents do not match signed checksums")
    record = authenticate(folder / "release.json", public)
    review = json.loads((folder / "review.json").read_bytes())
    if (review["发布编号"], review["发布件 SHA-256"]) != (record["release_id"], record["sha256"]):
        raise ValueError("Case references a different release")
    return {"release_id": record["release_id"], "case_integrity_verified": True,
            "watermark_as_reported": review["待核件水印"], "watermark_rechecked": False}


def encrypt_bundle(folder, recipient_file, target):
    recipient = recipient_file.read_text(encoding="ascii").strip()
    if not recipient.startswith("age1pq1") or len(recipient.split()) != 1:
        raise ValueError("Expected one native age hybrid recipient (age1pq1…)")
    package = io.BytesIO()
    with zipfile.ZipFile(package, "w", compression=zipfile.ZIP_STORED) as archive:
        for name in MEMBERS:
            archive.write(folder / name, name)
    if package.tell() > MAX_PACKAGE:
        raise ValueError("Case exceeds the 8 MiB transfer limit")
    with target.open("xb") as output:
        subprocess.run(["age", "-e", "-r", recipient], input=package.getvalue(),
                       stdout=output, check=True)


def check_case(source, public, identity=None, out=None):
    if source.is_dir():
        if identity or out:
            raise ValueError("Only encrypted cases use --identity and --out")
        return verify_bundle(source, public)
    if not identity or not out:
        raise ValueError("Encrypted cases need --identity and --out")
    if not source.is_file() or source.stat().st_size > MAX_PACKAGE + 65536:
        raise ValueError("Invalid case or excessive file size")
    # age returns plaintext on stdout. Require success before reading any ZIP entries.
    data = subprocess.check_output(["age", "-d", "-i", str(identity.resolve()), str(source.resolve())])
    out.mkdir(parents=True, exist_ok=True)
    final = out / uuid4().hex
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        folder = Path(tmp) / "case"
        folder.mkdir(mode=0o700)
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            if sorted(archive.namelist()) != sorted(MEMBERS) or any(
                    entry.compress_type != zipfile.ZIP_STORED or entry.flag_bits & 1
                    for entry in archive.infolist()):
                raise ValueError("Unexpected case archive format")
            for name in MEMBERS:
                (folder / name).write_bytes(archive.read(name))
        result = verify_bundle(folder, public)
        folder.rename(final)
    return {**result, "review": str(final / "review.html")}


def samples(path):
    if path.suffix.lower() in {".png", ".jpg", ".jpeg"}:
        with Image.open(path) as im:
            image = ImageOps.exif_transpose(im).convert("RGB")
            image.thumbnail((480, 300))
            return [("图片", image)]
    if path.suffix.lower() != ".mp4":
        raise ValueError("Expected PNG, JPEG or MP4")
    duration = float(subprocess.check_output(["ffprobe", "-v", "error", "-show_entries",
                     "format=duration", "-of", "csv=p=0", str(path)]))
    frames = []
    for i in range(24):
        sec = duration * i / 24
        data = subprocess.check_output(["ffmpeg", "-nostdin", "-v", "error", "-ss", str(sec),
            "-i", str(path), "-map", "0:v:0", "-frames:v", "1", "-vf",
            "scale=480:300:force_original_aspect_ratio=decrease", "-f", "image2pipe",
            "-vcodec", "png", "-"])
        if data:
            frames.append((f"约 {sec:.2f} 秒", Image.open(io.BytesIO(data)).convert("RGB")))
    if not frames:
        raise ValueError("No decodable frames")
    return frames


def dhash(image):
    pixels = image.convert("L").resize((17, 16), Image.Resampling.LANCZOS).tobytes()
    bits = 0
    for i in range(len(pixels) - 1):
        if i % 17 != 16:
            bits = (bits << 1) | int(pixels[i] > pixels[i+1])
    return bits


def thumbnail(frame):
    label, image = frame
    buf = io.BytesIO()
    image.save(buf, "JPEG", quality=88)
    return f'<figure><img src="data:image/jpeg;base64,{base64.b64encode(buf.getvalue()).decode()}"><figcaption>{label}</figcaption></figure>'


def ordered_pairs(a, b):
    """Mutual unique nearest neighbours, then longest monotone subsequence."""
    distances = [[(x ^ y).bit_count() for y in b] for x in a]
    paths = []
    for i, row in enumerate(distances):
        distance = min(row)
        j = row.index(distance)
        column = [other[j] for other in distances]
        if row.count(distance) != 1 or min(column) != distance or column.count(distance) != 1:
            continue
        # Minimize total distance when two sequences have equal length.
        best = max((path for path in paths if path[2][-1][2] < j), default=(0, 0, []))
        paths.append((best[0] + 1, best[1] - distance, best[2] + [(distance, i, j)]))
    return max(paths, default=(0, 0, []))[2]


def exhibit(original, candidate, details):
    left, right = samples(original), samples(candidate)
    a, b = [[dhash(img) for _, img in side] for side in (left, right)]
    rows = []
    if len(a) == len(b) == 1:
        pairs = [((a[0] ^ b[0]).bit_count(), 0, 0)]
    elif min(len(a), len(b)) == 1:
        pairs = [min(((x ^ y).bit_count(), i, j) for i, x in enumerate(a) for j, y in enumerate(b))]
    else:
        pairs = ordered_pairs(a, b)
        if len(pairs) < 2:
            rows.append(f"<p>缺少可区分的保序候选，仅展示首帧。</p><section>{thumbnail(left[0])}{thumbnail(right[0])}</section>")
            pairs = []
        elif len(pairs) > 5:
            pairs = [pairs[round(i * (len(pairs) - 1) / 4)] for i in range(5)]
    for distance, i, j in pairs:
        rows.append(f"<section>{thumbnail(left[i])}{thumbnail(right[j])}</section><p>梯度指纹差异 {distance} / 256 位</p>")
    return """<!doctype html><html lang="zh"><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:; style-src 'unsafe-inline'">
<title>作品核对单</title><style>body{font:16px/1.65 system-ui;max-width:1040px;margin:3% auto;padding:1em;color:#162536}
section{display:flex;break-inside:avoid}figure{width:49%;margin:0 1% 0 0}img{width:100%}pre{white-space:pre-wrap;overflow-wrap:anywhere;background:#eef4f7;padding:1em}</style>
<h1>作品核对单 · 待人工复核</h1><pre>""" + html.escape(details) + """</pre>
<h2>左侧为发布件，右侧为待核件</h2>
<p>图片直接并排。视频各均匀抽取至多 24 帧，按 dHash 距离及时间顺序选最多五组，时间为采样目标。无关作品也可能配对，共用游戏界面尤其容易误判。距离不代表抄袭概率。</p>
""" + "".join(rows) + """
<h2>提交前核对</h2><ol><li>保存原始回放、工程、首发后台记录及待核页面完整录屏，注明账号、链接、采集时间与方法。保留原文件。</li>
<li>逐段填写双方时间范围和相同的原创解说、剪辑或排版，排除公共素材、游戏原画和已授权使用。</li>
<li>按平台要求补充权属、身份及授权材料。检查链接隐私。勿分享密钥或口令。</li></ol>
<p>签名仅证明对应密钥签署相应数据。签名包需用独立公钥复核。未检出不排除复用。网址由用户填报，时间来自本机，不能独立证明首发、权属或侵权。</p></html>"""


def build_case(args, inspect):
    if args.recipient_file and not args.signing_key:
        raise ValueError("--recipient-file requires --signing-key")
    candidate, original = args.input.resolve(), args.original.resolve()
    record = authenticate(args.record, args.public_key)
    if digest(original) != record["sha256"]:
        raise ValueError("Reference does not match release SHA-256")
    before = digest(candidate)
    report = inspect(candidate, record)
    matched = report.get("authentic") is True and report["release_id_matches"]
    outcome = "受信签名及编号匹配" if matched else "未确认匹配"
    if report.get("veilmark_exit") == 5:
        outcome = "载荷签名无效，不能确认来源"
    elif report.get("veilmark_exit") == 6:
        outcome = "无签名或签发者未获本地信任，不能确认来源"
    elif report.get("status") == "signal-only":
        outcome = "仅检出信号，未恢复编号或签名"
    elif report.get("status") == "id-only":
        outcome = "仅读到编号，未恢复完整签名，仅供查找"
    elif report.get("status") == "not-detected":
        outcome = "未检出，仍需核对画面与原始工程"
    elif report.get("authentic") is True and not matched:
        outcome = "存在受信签名，但与指定发布记录不匹配"
    data = {
        "核对时间 UTC": datetime.now(timezone.utc).isoformat(),
        "记录创建 UTC（本机）": record["created_utc"],
        "发布编号": record["release_id"], "记录署名": record["label"],
        "发布记录签名": "通过指定公钥验证" if args.public_key else "未验证",
        "发布链接（填报）": args.source_url or "待补充", "待核链接（填报）": args.candidate_url or "待补充",
        "发布件 SHA-256": record["sha256"], "待核件 SHA-256": before,
        "文件字节": "一致" if report["exact_file_matches"] else "不同",
        "待核件水印": outcome,
        "待核件水印签名受信": report.get("authentic") is True,
        "水印编号、载荷编号与签发身份均匹配": report["release_id_matches"],
        "记录水印编号": record["watermark_id"], "待核件读出编号": report.get("watermark_id") or "无",
        "检测状态": report.get("status"), "引擎版本": report.get("veilmark_version"),
    }
    page = exhibit(original, candidate, "\n".join(f"{k}　{v}" for k, v in data.items()))
    if digest(candidate) != before or digest(original) != record["sha256"]:
        raise ValueError("Media changed during review")
    args.out.mkdir(parents=True, exist_ok=True)
    final = args.out / uuid4().hex
    with tempfile.TemporaryDirectory(dir=args.out) as tmp:
        folder = Path(tmp) / "case"
        folder.mkdir(mode=0o700)
        (folder / "review.html").write_text(page, encoding="utf-8")
        write_json(folder / "review.json", data)
        manifest = folder / "SHA256SUMS"
        if args.signing_key:
            shutil.copyfile(args.record, folder / "release.json")
            shutil.copyfile(Path(str(args.record) + ".sig"), folder / "release.json.sig")
            if authenticate(folder / "release.json", args.public_key) != record:
                raise ValueError("Release record changed during review")
            manifest.write_bytes(checksums(folder, EXHIBITS))
            sign(manifest, args.signing_key, CASE_NAMESPACE)
            verify_bundle(folder, args.public_key)
        else:
            manifest.write_bytes(checksums(folder, ("review.html", "review.json")))
        if args.recipient_file:
            sealed = Path(tmp) / "case.zip.age"
            encrypt_bundle(folder, args.recipient_file, sealed)
            final = final.with_suffix(".zip.age")
            sealed.rename(final)
            print(final)
            return
        folder.rename(final)
    print(final / "review.html")
