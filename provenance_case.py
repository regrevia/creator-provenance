"""Offline release signatures and human-review exhibits."""
import base64
import hashlib
import html
import io
import json
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from PIL import Image, ImageOps

NAMESPACE = "creator-provenance.release.v1"


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def sign(record, key):
    subprocess.run(["ssh-keygen", "-Y", "sign", "-n", NAMESPACE, "-f", str(key.resolve()),
                    str(record.resolve())], check=True)
    authenticate(record, Path(str(key) + ".pub"))


def authenticate(record, public):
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
            subprocess.run(["ssh-keygen", "-Y", "verify", "-n", NAMESPACE, "-I", "creator",
                            "-f", str(allowed), "-s", str(signature.resolve())],
                           input=data, stdout=subprocess.DEVNULL, check=True)
    result = json.loads(data)
    if not isinstance(result, dict) or result.get("schema") != 1:
        raise ValueError("Unsupported release record")
    if result.get("signature_namespace") and not public:
        raise ValueError("Expected a signed record")
    return result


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


def exhibit(original, candidate, details):
    left, right = samples(original), samples(candidate)
    a, b = [[dhash(img) for _, img in side] for side in (left, right)]
    pairs = sorted(((x ^ y).bit_count(), i, j) for i, x in enumerate(a) for j, y in enumerate(b))
    used_a, used_b, rows = set(), set(), []
    for distance, i, j in pairs:
        if i in used_a or j in used_b:
            continue
        used_a.add(i)
        used_b.add(j)
        rows.append(f"<section>{thumbnail(left[i])}{thumbnail(right[j])}</section><p>梯度指纹差异 {distance} / 256 位</p>")
        if len(rows) == 5:
            break
    return """<!doctype html><html lang="zh"><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:; style-src 'unsafe-inline'">
<title>作品核对单</title><style>body{font:16px/1.65 system-ui;max-width:1040px;margin:3% auto;padding:1em;color:#162536}
section{display:flex;break-inside:avoid}figure{width:49%;margin:0 1% 0 0}img{width:100%}pre{white-space:pre-wrap;overflow-wrap:anywhere;background:#eef4f7;padding:1em}</style>
<h1>作品核对单 · 待人工复核</h1><pre>""" + html.escape(details) + """</pre>
<h2>左侧为发布件，右侧为待核件</h2>
<p>图片直接并排。视频各均匀抽取至多 24 帧，按 dHash 距离选最多五组，时间为采样目标。无关作品也会配对，共用游戏界面尤其容易误判。距离不代表抄袭概率。</p>
""" + "".join(rows) + """
<h2>提交前核对</h2><ol><li>保存原始回放、工程、首发后台记录及待核页面完整录屏，注明账号、链接、采集时间与方法。保留原文件。</li>
<li>逐段填写双方时间范围和相同的原创解说、剪辑或排版，排除公共素材、游戏原画和已授权使用。</li>
<li>按平台要求补充权属、身份及授权材料。检查链接隐私。勿分享密钥或口令。</li></ol>
<p>签名仅证明对应密钥签署相应数据。未检出不排除复用。网址由用户填报，时间来自本机，核对单可编辑，不能独立证明首发、权属或侵权。</p></html>"""


def build_case(args, inspect):
    candidate, original = args.input.resolve(), args.original.resolve()
    record = authenticate(args.record, args.public_key)
    if digest(original) != record["sha256"]:
        raise ValueError("Reference does not match release SHA-256")
    before = digest(candidate)
    report = inspect(candidate, record)
    matched = report.get("authentic") is True and report["release_id_matches"]
    outcome = "受信签名及编号匹配" if matched else "未确认匹配"
    if report.get("status") == "id-only":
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
        folder.mkdir()
        (folder / "review.html").write_text(page, encoding="utf-8")
        write_json(folder / "review.json", data)
        (folder / "SHA256SUMS").write_text("".join(f"{digest(p)}  {p.name}\n" for p in sorted(folder.iterdir())))
        folder.rename(final)
    print(final / "review.html")
