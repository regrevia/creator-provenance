# Creator Provenance

Local image and video provenance for creators. Sign releases, compare suspected copies, and share an independently verifiable review with optional encryption.

给剪映等编辑器导出的图片和视频加上可见署名和隐藏水印。发现疑似转载时，生成一份带时间位置、画面对照、文件摘要和签名的核对单。接收方可以离线验证材料完整性，创作者保留私钥和隐藏水印检测密钥。

**能力边界**　AI 重绘、遮挡和平台转码都可能破坏水印。签名证明相应密钥签过指定数据。工具不能保证阻止重绘，也不判定著作权归属或侵权。

[现成工具对比与实测](COMPARISON.md) · [算法与密码学方案](DESIGN.md) · [材料清单](RESEARCH.md) · [MIT 许可](LICENSE)

如果只想嵌入和验证隐藏水印，直接使用 [Veilmark](https://github.com/khoichon/veilmark) 即可。本项目适合需要把**发布记录、待核件和画面对照**交给另一人核对的场景。视频抽帧只供浏览，抽样时间可能偏离真实剪辑位置。

## 选一个入口

| 需要做的事 | 命令 | 依赖 |
|---|---|---|
| 给图片或视频签发水印与发布记录 | `seal` | Veilmark、FFmpeg、OpenSSH |
| 在创作端核对水印及文件哈希 | `verify` | 同上，需原本的信任配置与模式密钥 |
| 为疑似转载生成画面对照 | `case` | 同上，加密时另需 age |
| 收到材料后独立复核签名 | `check-case` | OpenSSH，解密时另需 age |

## 安装

所有命令使用 Python 3.11+、[uv](https://docs.astral.sh/uv/) 与支持 `ssh-keygen -Y` 的 OpenSSH。示例使用 macOS 或 Linux 终端。

```sh
git clone https://github.com/regrevia/creator-provenance.git
cd creator-provenance
uv sync --locked
uv run creator-provenance --help
```

仅核对别人发来的签名包时，可直接跳到[接收方核验](#接收方核验)。创作端另需带 ffprobe、libx264 的 FFmpeg 和 [Veilmark](https://github.com/khoichon/veilmark)。macOS 可用 `brew install ffmpeg`。

```sh
uv tool install 'git+https://github.com/khoichon/veilmark.git@62ac87c631734f8d1e7012cedbfb4592f2f54d6c'
veilmark keys init --label "我的签发身份"
ssh-keygen -t ed25519 -f ~/.ssh/creator-release
ssh-keygen -lf ~/.ssh/creator-release.pub
```

只在首次使用时创建密钥。设置口令并离线备份。Veilmark 身份用于签署水印载荷，可用 `VEILMARK_HOME` 选择专用库。独立的 OpenSSH 密钥签署发布记录和核对清单。不要复用登录密钥。通过独立可信渠道确认签名公钥指纹。不要发送任何私钥、口令或隐藏模式密钥。

## 发布时

```sh
uv run creator-provenance seal cover.png episode.mp4 --out releases \
  --label '@示例创作者' --signing-key ~/.ssh/creator-release
```

- 支持不透明 PNG、JPEG、常规 SDR MP4。macOS 默认使用冬青黑体，其他系统可用 `--font /path/to/font.ttc` 选择中文字体。已有可见署名时用 `--already-visible`，发布前人工确认署名。
- 每个成功作品生成独立目录，包含成品、发布记录 `release.json`、签名 `release.json.sig` 和水印检测报告。批量中某件失败会继续处理其余文件，最终返回非零状态。省略 `--signing-key` 时没有记录签名，后续仅可用 `verify` 参考。
- 对外只发布成品。原始回放、草稿、完整签发目录、首发链接和平台后台凭证单独留存。不要手改记录。

## 发现疑似转载时

把 ID 换成发布编号。original 指签发后的成品，candidate 指依法保存的待核文件。可选网址只记录在核对单中，请先移除隐私参数。

```sh
R=releases/ID
uv run creator-provenance verify candidate.mp4 --record "$R/release.json" \
  --public-key ~/.ssh/creator-release.pub

uv run creator-provenance case candidate.mp4 --original "$R/episode.mp4" \
  --record "$R/release.json" --public-key ~/.ssh/creator-release.pub \
  --signing-key ~/.ssh/creator-release --out cases \
  --source-url '原作公开链接' --candidate-url '待核公开链接'
```

`verify` 分别报告水印验签、编号与身份匹配、发布记录验签和文件字节一致性。只恢复编号（`id-only`）不能确认来源。转码后文件摘要可能不同，即使水印仍有效。核验未通过会返回非零状态，仍可单独运行 `case` 做人工对照。

`case` 生成的 `review.html` 可离线查看或打印。图片直接对照。视频按时间顺序挑选最多五组抽样帧，重复画面可能只展示首帧。请人工核对具体解说、时间段和原创表达。若省略 `--signing-key`，仅生成本地未签名核对单，不可交给 `check-case` 验签。

### 可选的加密交付

双方安装 [age 1.4+](https://github.com/FiloSottile/age/releases/tag/v1.4.0)，macOS 可用 `brew install age`。接收方在仓库外生成一次专用混合密钥，保护好未加口令的 identity 文件，只将 recipient.txt 公钥通过可信渠道交给创作者。

```sh
age-keygen -pq -o ~/.ssh/creator-review.identity
age-keygen -y -o ~/recipient.txt ~/.ssh/creator-review.identity
```

创作者确认收件人公钥后，在上面的签名 `case` 命令追加 `--recipient-file ~/recipient.txt`。一次只接受一个 `age1pq1…` 公钥。输出单个 `.zip.age`，仅含核对单及缩略图、摘要、发布记录、清单与签名。原文件名、填报链接和署名在包内可见。仅通过受信渠道发送。不要把本机工作目录或原始素材一并发送。

## 接收方核验

先独立核对创作者签名公钥的指纹。以下两条命令按材料类型任选其一。

```sh
# 收到完整的六文件签名目录
uv run creator-provenance check-case cases/ID --public-key ~/creator-release.pub

# 收到加密包
uv run creator-provenance check-case received.zip.age --public-key ~/creator-release.pub \
  --identity ~/.ssh/creator-review.identity --out opened
```

只有解密、清单验签、四个文件哈希及发布记录签名核对均成功才交付解密目录。成功返回 `case_integrity_verified`，只代表签署的材料通过完整性复核。接收端不会重新检测水印。包内不能多放文件。加密前 ZIP 限 8 MiB。明文暂存区和解密后的文件需要另行保护。

### 不安装本项目也能复核

拿到六文件明文目录后，可在目录内用 macOS 的 OpenSSH 和 shasum 复核两份签名与四个文件的字节。先从其他可信渠道核对 `~/creator-release.pub` 的指纹，勿盲信包内附带的公钥。任一命令失败就停止。此方法不会核对 JSON 字段之间的关系或重新检测水印。

```sh
(
  set -e
  trust=$(mktemp)
  trap 'rm -f "$trust"' EXIT
  printf 'creator %s\n' "$(cat ~/creator-release.pub)" > "$trust"
  ssh-keygen -Y verify -f "$trust" -I creator -n creator-provenance.review.v1 -s SHA256SUMS.sig < SHA256SUMS
  shasum -a 256 -c SHA256SUMS
  ssh-keygen -Y verify -f "$trust" -I creator -n creator-provenance.release.v1 -s release.json.sig < release.json
)
```

## 复现与许可

```sh
uv run python -m unittest -v
```

加密测试使用 age 1.4+ 和临时密钥。未安装 age 时跳过该项。测试不下载模型。项目代码使用 MIT 许可，外部工具及论文模型遵循各自许可。请勿向公开 issue 上传未公开媒体、核对单或密钥。
