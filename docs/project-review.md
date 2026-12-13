# 用 Git 审阅 GX Works2 和 GX Works3 工程

把保存后的工程导出到单独的目录，Git 就可以逐个程序、声明表和注释表显示差异。原始 `.gxw`、`.gx3` 仍由 GX Works 和现有工程编辑流程维护。导出不会启动原生软件、连接 PLC、暂存文件或创建提交。

## 从哪里开始

| 入口 | 如何选择输入 | 得到什么 |
|---|---|---|
| 本地 MCP 和使用本地 MCP 的 DSH | 调用 `export_project_review`，传入绝对路径 `path`，或使用当前选择的 GX2 项目保存版本 | 生成 `output_dir`，可与另一个文件或版本比较 |
| Web 工作台 | 在「版本历史」选择含 GXW 或 ST 源文件的版本，点击「下载 Git 审阅目录 (ZIP)」 | 下载所选版本的目录，无需激活该版本 |
| Python | 用 `application.review_export` 指定已有 GXW 或 GX3 文件 | 与本地 MCP 相同的目录和结果摘要 |

![在版本历史中选择 v0002 下载 Git 审阅目录，当前版本仍为 v0003](../resources/assets/project-review.png)

图中的示例工程启用的是 `v0003`。选中 `v0002` 后，下载链接指向 `v0002`，当前版本保持不变。

### 本地 MCP

导出当前选中的 GX2 版本时，只需传入 `output_dir`。有多个保存版本时，`version_id` 选定目标版本，`base_version_id` 选定同一项目内供比较的旧版本。

```json
{
  "output_dir": "D:\\reviews\\line-1",
  "version_id": "v002",
  "base_version_id": "v001"
}
```

直接读取工程文件时用 `path`，有旧文件时还可传 `base_path`。两个文件都应是 GXW，或都是 GX3。文件模式不改变当前工程选择。将输出放在受管工作区外的独立目录。

```json
{
  "path": "D:\\projects\\line-2.gx3",
  "base_path": "D:\\projects\\line-2-previous.gx3",
  "output_dir": "D:\\reviews\\line-2"
}
```

精简模式用 `gxworks_discover(name="export_project_review")` 查看参数，再用 `gxworks_apply` 执行。Web 托管会话不开放服务器任意路径写入。下载接口为 `GET /api/projects/{project_id}/versions/{version_id}/exports/review.zip`。

### Python

在仓库根目录使用已安装工程依赖的 Python 环境。

```powershell
$env:PYTHONPATH = "src"
$env:GXW2_KNOWLEDGE_MODE = "references_only"
python -m application.review_export D:\projects\old.gxw D:\reviews\line-1
python -m application.review_export D:\projects\new.gxw D:\reviews\line-1 --base D:\projects\old.gxw
```

要保留两个版本的审阅目录，也可以分别导出到 `previous` 和 `current`，执行 `git diff --no-index -- previous current`。若一个版本未能读取某个对象，先查两边的 `coverage.json`，再判断 Git 显示的文件缺失是否代表工程删除。

## 目录与差异

| 文件 | 内容 |
|---|---|
| `project.json` | 格式、CPU、程序清单、原工程对象与审阅文件的对应关系 |
| `programs/<POU>/body.st` | ST 正文。GX3 有多个 ST 块时分别保存在 `blocks/`，`order.json` 保留顺序 |
| `programs/<POU>/inline/*.st` | GX3 Inline ST，由梯形图中的块 ID 关联 |
| `programs/<POU>/ladder.json` | GX2 有序指令和文本记录，或 GX3 顺序梯级、单元、操作数及分支 |
| `logic.json`、`layout.json` | FBD 节点与逻辑连接、画布位置与走线。GX3 按工作表分目录 |
| `labels/*.json` | 全局、局部、结构和可读设备分配。不同作用域或同名表分开存放 |
| `comments/*.json` | 按原始注释表分文件，保留软元件身份和注释文本 |
| `coverage.json` | 已导出路径、部分解析、无法读取、未纳入审阅的成员及原因 |

文本使用 UTF-8 和 LF。目录名会处理 Windows 保留名、非法字符、同名和大小写冲突。相同输入重复导出的内容一致。只保存了 ST 源文件的版本可导出正文，缺少的原生表会记录在覆盖说明中。

指定旧工程后，`comparison.changes` 按源对象列出差异，最多显示 30 项。ST 变化包含文本片段、改动行上的写入目标 `changed_writes` 和[读写对象变化](st-references.md)。例如把 `D10 := D0 + 1;` 改成 `D10 := D0 + 2;`，写入目标仍为 `D10`，没有新增读写对象。这些信息描述静态源码，不能推断所有下游输出或实际运行结果。

目录首次生成返回 `created`，内容一致返回 `unchanged`。更新已有导出时，旧工程必须能复现原目录内的受管文件。若存在手工修改、同名文件冲突或无法确认对象是否被移除，改用新目录导出。更新只涉及相应的审阅文件，其他笔记和 Git 元数据保持原样。

## 实现边界

```mermaid
flowchart LR
    A[GX2 保存版本或 GXW 文件] --> B[GXW 源码与声明读取器]
    C[GX3 文件] --> D[GX3 成员与语言读取器]
    B --> E[单版本审阅对象]
    D --> E
    F[已保存的独立 ST 源文件] --> E
    E --> G[稳定文本与覆盖说明]
    E --> H[版本比较与 ST 引用分析]
    G --> I[本地目录或 Web 下载 ZIP]
```

SFC、原生编译产物和未解码的存储记录按覆盖说明处理。审阅目录没有反向导入入口。保存、原生编译、冷重开和行为验证的结果仍由[工程交付流程](engineering-delivery.md)记录。
