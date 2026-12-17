# Creator Provenance

面向独立创作者的本地发布工具。把剪映等编辑器导出的图片和视频批量加上自定义可见署名和可验签的隐式水印，每个作品生成独立发布记录。

## 安装

需要 Python 3.11+、FFmpeg（含 ffprobe、libx264）和 Veilmark。 macOS 可用 `brew install ffmpeg`。已验证的 Veilmark 版本为 `62ac87c631734f8d1e7012cedbfb4592f2f54d6c`。

```sh
uv tool install 'git+https://github.com/khoichon/veilmark.git@62ac87c631734f8d1e7012cedbfb4592f2f54d6c'
uv sync
veilmark keys init --label "我的签发身份"
```

用 Veilmark 本机终端设置私钥口令。可设置 `VEILMARK_HOME` 选择专用密钥库，签发和核验使用同一个库。也可以沿用已有签发身份。请把密钥库与公开发布目录分开存放。

## 批量签发

```sh
uv run creator-provenance seal cover.png episode.mp4 --out releases --label '@示例创作者'
```

支持不透明 PNG、JPEG 和常规 SDR MP4。中文署名在 macOS 默认使用冬青黑体，也可用 `--font /path/to/font.ttc` 指定支持对应文字的字体。如果剪映已经合成了完整可见署名，加 `--already-visible` 沿用现有版式。

每个作品在自己的发布目录中包含媒体文件、`release.json` 和 `verification.json`。发布目录只在该文件验签成功后出现。批量遇到失败文件会继续尝试其他文件，进程在存在任何失败时返回非零状态。工作文件在临时目录中处理。可以把发布链接和草稿位置记在自己的发布档案中。

## 核验有疑问的媒体

```sh
uv run creator-provenance verify candidate.mp4 --record releases/<发布编号>/release.json
```

结果包括签名、签发身份以及发布编号是否匹配。`exact_file_matches` 只比对字节哈希。转载件经过转码仍可能通过签名及编号核对，字节哈希会随转码变化。`id-only` 可以用于查找发布记录，表示当前文件未能恢复完整签名，命令返回非零。核验私有模式的水印需要对应的本地模式密钥及受信身份。报告默认留在本地。

隐式水印依赖 [Veilmark](https://github.com/khoichon/veilmark) 的像素信号与 Ed25519 签名。耐受能力随素材和处理变化。严重剪裁、遮挡或重绘可能使信号丢失。发布前可用平台转码副本单独验签。MIT 许可。

## 维权准备（0.2，推荐）

用支持 `ssh-keygen -Y` 的 OpenSSH 建立专用 Ed25519 密钥。设置口令，在独立渠道留存公钥指纹，离线备份。不要复用登录密钥。此密钥签署发布记录，Veilmark 身份签署水印载荷。两者分开管理。

```sh
ssh-keygen -t ed25519 -f ~/.ssh/creator-release
ssh-keygen -lf ~/.ssh/creator-release.pub
uv run creator-provenance seal cover.png episode.mp4 --out releases --label '@示例创作者' --signing-key ~/.ssh/creator-release
```

发布时只上传成品。保留原始工程、整个发布目录和发布后台凭证。指定签名密钥时程序会签署 release.json 原始字节、用相邻 .pub 回验，失败则不交付该件。不要手改记录。验证签名记录时给 verify 增加 `--public-key ~/.ssh/creator-release.pub`。始终从独立可信渠道指定公钥，避免接受被替换的记录和公钥。旧版无签名记录仅供 verify 本地参考。

发现疑似转载时，将下方 ID 换成自己的发布编号。original 指已签发的成品，candidate 是合法保存的待核件。可选的两个网址仅写入报告，程序不会访问它们。

```sh
R=releases/ID
uv run creator-provenance case candidate.mp4 --original "$R/episode.mp4" --record "$R/release.json" --public-key ~/.ssh/creator-release.pub --out cases --source-url '原作链接' --candidate-url '待核链接'
```

打开终端输出的 review.html，可离线查看或打印为 PDF。review.json 为摘要，SHA256SUMS 用于核对传输差错。核对单和校验和自身未签名。case 成功只表示已生成核对单。若要复核发布记录，可用 OpenSSH 单独验证，无需分享私钥或水印模式密钥。

```sh
printf 'creator %s\n' "$(cat ~/.ssh/creator-release.pub)" > allowed_signers.txt
ssh-keygen -Y verify -f allowed_signers.txt -I creator -n creator-provenance.release.v1 -s "$R/release.json.sig" < "$R/release.json"
```

不要把含隐私链接的核对单或未公开素材提交进 Git。测试运行 `uv run python -m unittest -v`。详见[研究与实测](RESEARCH.md)。
