# 来源与依赖

本项目从 onlineHTR 的 `src/htr/ocr_annotation` 标注台及其 OCRPage 合同独立整理，来源工作区基于 `ad9b2c26b5e45184a60f9eb21e0fd82d9d16dd67`。笔记、OCR 和层级工作台的浏览器素材来自同一工作区。独立版本新增通用清单、安装入口、合成样例生成和独立检查。

运行依赖 Pydantic 2.11.7 及其解析依赖，许可证以安装包附带的元数据为准。标准库用于 HTTP、文件锁、归档及 JSON。Playwright 1.48.0 仅用于可选浏览器测试。Python 3.10 和 Chromium 130 已用于本轮验证。

`src/docannotate/demo_data/` 的两页 PNG 使用自行编写的合成笔记文字与 Noto Serif CJK（SIL Open Font License 1.1）绘制。可选的 `examples/build_demo_images.py` 用于在开发环境中重生成，需 Pillow 与相应字体。发行包只包含栅格图片，演示无需本地额外安装字体或 Pillow。

本项目采用仓库所有者选定的 MIT 许可证。 [MIT License](LICENSE)
