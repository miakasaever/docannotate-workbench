# DocAnnotate · 文档标注工作台

在浏览器里为扫描件、笔记和文档页面标注**文字、区域框、阅读顺序与层级关系**。支持导入已有 OCR 结果逐框核验，也可以从 PNG 或 JPEG 开始手工画框、转写。保留原图和导入初稿，核验结果、进度与版本单独保存并可导出为 JSON。

| 工作模式 | 适用数据 | 可完成的操作 |
|---|---|---|
| 笔记核验 | 已有候选区域框的页面 | 分别确认文字、框和结构，拖动角点、拆分大框、删除或恢复空框，调整页内顺序和父级 |
| 文档层级核验 | 带标题候选的多页文档，也支持从空页画框开始 | 新建、排除或合并标题，调整阅读顺序和跨页父级，逐页审核并提交 |
| OCR 转写 | 原图与已有 OCRPage，或只有原图 | 对照 OCR 初稿核对文字，手工补框和转写，导出转写记录 |

## 快速开始

在仓库根目录执行。需要 Python 3.10+、现代浏览器和支持 POSIX 文件锁的系统，例如 Linux。Pydantic 随安装获取。

```bash
python -m venv .venv
. .venv/bin/activate
python -m pip install .

docannotate demo --out ./workspace/demo
docannotate serve --package ./workspace/demo/package \
  --workspace ./workspace/demo-notes --port 8789
```

打开终端打印的地址。上面的命令使用 `http://127.0.0.1:8789/`。样例有两页合成中文笔记。试着把第 2 个框的「阳影」改为原图的「阴影」，然后确认该区域。第 3 个框为空，可以在「更多区域操作」中删除。

样例只需生成一次。下次运行同一条 `serve` 命令即可继续。试用跨页层级核验时，将 `--package` 改为 `./workspace/demo/hierarchy-package`，并用 `./workspace/demo-tree` 作为工作目录。端口占用时可以换端口，或传入 `--port 0` 由系统分配。

## 导入自己的数据

### 已有区域框或 OCR 初稿

按照 [示例清单](examples/dataset.example.json) 把数据组织为文档、页面和区域。图片路径相对于清单文件。区域框使用原图未应用 EXIF 旋转的像素坐标 `[x1, y1, x2, y2]`，以左上角为原点。`text: null` 表示待转写，区域列表给出初始阅读顺序。

```bash
mkdir -p ./workspace
docannotate schema > ./workspace/dataset-input.schema.json
docannotate pack --manifest ./data/dataset.json --mode notes \
  --out ./workspace/input-package
docannotate serve --package ./workspace/input-package \
  --workspace ./workspace/reviews --port 8789
```

`--mode notes` 要求每页已有候选框。父级须在同页，并在子区域之前。跨页标题树使用 `--mode hierarchy`。两种模式分别使用自己的输入包和工作目录。如果识别工具已经导出了 OCRPage，可在 OCR 转写页面配对导入原图与 OCRPage。

### 只有 PNG 或 JPEG 图片

```bash
docannotate add-images --workspace ./workspace/transcriptions \
  ./data/page-01.jpg ./data/page-02.png
docannotate serve --workspace ./workspace/transcriptions --port 8789
```

打开图片后即可手工画框和转写。

## 保存、恢复与导出

保存失败时，笔记和层级页面会保留当前输入，并提供重试或下载草稿的入口。两个标签页提交同一旧版本时，先保存的一方写入新版，另一方会看到版本冲突，可下载自己的草稿再载入服务端版本。点击确认后，进度以服务端保存的状态为准。

工作区首次由 `serve` 初始化。页面中可以下载核验记录。使用命令行时，可停止服务后在原终端执行下列命令，或另开终端并激活同一虚拟环境。导出目标须为新文件。

```bash
docannotate status --package ./workspace/input-package \
  --workspace ./workspace/reviews
docannotate export --package ./workspace/input-package \
  --workspace ./workspace/reviews --out ./workspace/annotations.json
```

导出中会保留各条记录的确认状态。OCR 转写工作区用同样的命令，省略 `--package`。备份或迁移时，将输入包和工作目录一起保存。

## 部署与维护

服务默认绑定 `127.0.0.1`，面向单机工作区。若服务运行在远程服务器，可通过 SSH 转发端口，在自己电脑的浏览器访问 `http://127.0.0.1:8789/`。

```bash
ssh -N -L 8789:127.0.0.1:8789 user@server
```

数据适配、版本化存储和浏览器交互分别维护。运行 `python -m unittest discover -s tests -v` 可检查导入、保存和导出。需要验证浏览器操作时，按维护说明启用可选测试依赖。

[维护与并发行为](MAINTENANCE.md) · [项目来源与依赖声明](NOTICE.md) · [MIT 许可证](LICENSE)
