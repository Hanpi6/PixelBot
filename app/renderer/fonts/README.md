卡片使用的字体，随项目一起部署，不依赖服务器上安装了什么字体。每个 `.json` 是一套字体，后台「卡片外观」可以选择。

## 新增一套字体

1. 把 `.ttf` 或 `.otf` 放进这个目录
2. 复制 `default.json`，改文件名（只用英文和数字）和里面的内容：

```json
{
  "name": "后台显示的名字",
  "order": 3,
  "roles": {
    "text": {"en": {"file": "英文.ttf"}, "cn": {"file": "中文.otf"}},
    "strong": {"en": {"file": "英文.ttf"}, "cn": {"file": "中文.otf"}},
    "display": {"en": {"file": "英文.ttf"}, "cn": {"file": "中文.otf"}}
  }
}
```

- `text` 正文，`strong` 标题和名字，`display` 数字；只写 `cn` 时英文也用它
- `scale` 相对大小，用来让中文和英文看起来一样高
- `grid` 点阵字体一个字有几格（Minecraft 英文 8，中文 16），会自动选整数倍，边缘才清楚
- `bold` 点阵字体加粗几格，例如 0.5

资源包里的贴图字体可以用 `scripts/build_fonts.py` 转成 TTF。

## 目前的文件

- `CardSans-Regular.ttf`、`CardSans-Bold.ttf`：Noto Sans SC，只保留 GB2312、Big5 常用字、英文和常用符号
- `CardPixel.ttf`：Jersey 20
- `CardSymbol.ttf`：123 个符号：ዞ（U+12DE，Hypixel 工作人员的称号）、SkyBlock 徽章和物品说明里的符号，按 GNU Unifont 16.0.04 的点阵画成。每套字体都没有的字才会用到它，用 `scripts/build_fonts.py hex` 生成
- `MinecraftCN.otf`：GNU Unifont 15.1 的中文部分，也就是 Minecraft 自带的中文字体

Noto Sans SC、Jersey 20 和 Unifont 使用 SIL Open Font License 1.1，授权原文见 `OFL-*.txt`
