# 从模板新建 GX3 和 PCW 坐标凸轮

本地 MCP 和 Python 的 `application.bus_motion` 提供两个同名入口。它们共用 `cams`、`axes`、[`motion` 工程配置](motion-project.md)、采样求解和导出策略。CPU 和模块地址继承模板。`.pcw` 生成无需启动原生软件。`.gx3` 模板须先由本机 GX Works3 无头确认块口令状态。

| 目标工程 | 工具 | 凸轮编号 | 每表坐标数 | 模块容量 |
| --- | --- | --- | --- | --- |
| GX3，RD77GF4 | `create_gx3_cam_project` | 1–1024 | 2–65,535 | 3,145,728 字节 |
| PCW，QD77MS2/4/16 | `create_pcw_project` | 1–256 | 2–16,384 | 262,144 字节 |

模块规格见三菱 [iQ-R 同步控制手册](https://www.mitsubishielectric.com/dl/fa/document/manual/ssc/ib0300249eng/ib0300249engj.pdf#page=22)和 [Q/L 同步控制手册](https://dl.mitsubishielectric.com/dl/fa/document/manual/ssc/ib0300174/ib0300174n.pdf#page=41)。

默认的本地 MCP 连接可直接调用表中的工具。使用 `--tool-mode compact` 时，先用 `gxworks_discover` 查询，例如传入 `{"query":"新建 RD77GF4 凸轮","category":"motion"}`。再用 `{"name":"create_gx3_cam_project"}` 取得完整参数，按返回的 `via` 调用 `gxworks_apply`，把工具名放在 `name`、请求对象放在 `arguments`。读回工程用 `gxworks_read` 调用 `inspect_motion_project`。两种模式使用相同的文件与限值检查。

## 准备一次模板

1. **GX3**　在 GX Works3 中创建或打开目标工程，添加 RD77GF4，打开该模块的「模块扩展参数」。待 Simple Motion 初始化后退出模块编辑器，保存为 ZIP 格式的 `.gx3`。仅添加模块后首次保存的文件可能还没有运动数据。若有多个 RD77GF4，按 `diagnose_cam_curve` 提示的完整成员名指定 `module_member`。
2. **PCW**　在 Simple Motion 中新建工程，选用实际 CPU、模块和起始地址，保存为 `.pcw`。模板需有一个活动的 QD77MS2、QD77MS4 或 QD77MS16 模块。
3. 两端均用 `template_path` 传绝对路径。先用 `diagnose_cam_curve` 核对 `model`、`axes`、`cams`。默认要求目标模块的凸轮列表为空。放大器分配默认沿用模板，也可用 `motion.system_path` 从同型号工程导入全部轴的驱动设置。
4. 省略 `template_path` 时，工具在服务所在用户的 `%LOCALAPPDATA%\gxworks-agent\templates\` 目录查找 `RD77GF4.gx3` 或 `QD77MS2.pcw`。模板由本机提供。更换 CPU、模块或硬件配置时显式指定对应模板。

## 一次创建两张表并调整轴 1

以下请求可直接用于 `create_pcw_project`。调用 `create_gx3_cam_project` 时将模板换成 `D:/cams/blank.gx3`，也可以省略路径使用本机默认模板。示例按 pulse ×1 轴编写。第一张表按[追剪算例](flying-shear-sampling.md)的六个锚点求解，第二张表保留五组正负位移坐标。

```json
{
  "template_path": "D:/cams/blank.pcw",
  "output_policy": "preview",
  "axes": [
    {"axis": 1, "pulses_per_revolution": 24000, "travel_per_revolution": 12000, "speed_limit": 140000}
  ],
  "cams": [
    {
      "cam_number": 1,
      "points": [
        {"master": 0, "position": 0}, {"master": 300, "position": 75},
        {"master": 450, "position": 150}, {"master": 600, "position": 225},
        {"master": 900, "position": 300}, {"master": 1500, "position": 0}
      ],
      "motor": {
        "master_rpm": 60, "position_units_per_load_rev": 1500, "motor_to_load_ratio": 1,
        "max_rpm": 60, "max_accel_rpm_s": 500, "max_decel_rpm_s": 500, "max_jerk_rpm_s2": 15000
      },
      "sync": [{"first": 300, "last": 600, "ratio": 0.5}],
      "sampling": {
        "strategy": "constrained", "max_points": 64, "divisions": 600,
        "max_position_error": 2, "max_velocity_error": 12, "max_velocity_jump": 20,
        "max_acceleration": 500, "max_jerk": 15000
      }
    },
    {
      "cam_number": 12,
      "points": [
        {"master": 0, "position": 0}, {"master": 250, "position": -125},
        {"master": 500, "position": 0}, {"master": 750, "position": 150},
        {"master": 1000, "position": 0}
      ],
      "motor": {"master_rpm": 1, "position_units_per_load_rev": 1000, "motor_to_load_ratio": 1, "max_rpm": 5}
    }
  ]
}
```

完整模式直接调用相应工具。精简模式先用 `gxworks_discover(name="create_gx3_cam_project")` 查参数，再向 `gxworks_apply` 传入同一 `name` 和上面的 `arguments`。PCW 使用 `create_pcw_project`。Python 用同名函数接收 `**request`。

预览会在内存中写入和回读工程。示例两端都得到 16 点和 5 点。PCW 占 168 字节，GX3 占 4,096 字节。核对 `cams` 中各表的周期、行程、点数和 `motion_check`，将 `output_policy` 改为 `checked`，增加同格式的新 `output_path`，例如 `D:/cams/shear-new.gx3`。检查 `published=true`。目标已存在时返回 `OUTPUT_EXISTS`。

## 追加或修改

要在已有工程的副本中增加一张表，使用同一个创建工具，将上次的输出作为 `template_path`。例如，下面的请求给 GX3 追加 1024 号表，PCW 可改用 256 以内的空闲编号和对应文件路径。

```json
{
  "template_path": "D:/cams/shear-new.gx3",
  "output_path": "D:/cams/shear-three.gx3",
  "append": true,
  "cams": [{
    "cam_number": 1024,
    "points": [{"master": 0, "position": 0}, {"master": 200, "position": 80}, {"master": 400, "position": 0}],
    "motor": {"master_rpm": 1, "position_units_per_load_rev": 1000, "motor_to_load_ratio": 1, "max_rpm": 5}
  }]
}
```

`preserved_cam_numbers` 列出保留的编号。`cams`、`point_count` 和运动检查覆盖本次新增表，`cam_storage_bytes` 统计该模块新旧表的合计。编号冲突时整批停止。修改已有曲线用 `adjust_cam_curve`。查看输出坐标用 `diagnose_cam_curve` 传输出路径和 `cam_number`。

## 参数与结果

- 每张表提供唯一的 `cam_number` 和 `points` 或同号 `csv_path`，二选一。两端均接受 QD77MS 零选项及零尾值的 101 型坐标 CSV，或 RD77GF4 带 `[HEADER]` 和周期、行程的 101 型脉冲 CSV。后者沿用文件行程，显式填写的 `stroke` 须与文件相符。
- 坐标为整数脉冲。主轴从零开始严格递增。末点主轴值为周期，可传相等的 `cycle_length` 核对。未提供行程时取输出绝对值峰值，全零曲线需给出正行程。末点与首点的输出差必须等于 `cycle_advance`，默认 0。
- 省略 `sampling`、`point_count` 和 `subdivisions` 时原样写入。指定采样时按各表的锚点和约束独立求解。固定采样可使用表中列出的点数范围，约束搜索另受 `max_candidates` 等[计算预算](flying-shear-sampling.md)限制。
- PCW 每个坐标占 8 字节。GX3 按每张表的原生 CSV 长度分配 2 KiB 存储块。若保留其他类型的曲线，`cam_storage_estimated=true` 表示总量含估算，接近上限时可在原生凸轮数据一览中点「大小计算」。
- `axes` 可省略。每个轴号出现一次。pulse ×1 轴的 Pr.2、Pr.3、Pr.8 分别用 pulse/转、pulse/转、pulse/s。RD77GF4 也可编辑毫米 ×1 轴，原始单位依次为 pulse/转、0.1 μm/转、0.01 mm/min。`axes` 简写保留轴单位和倍率。编辑其他轴参数可改用 `motion.axis_parameters`。`hardware_configuration="inherited_from_template"` 表示硬件分配沿用模板。`sync` 用于曲线求解和同步区间检查，控制器的同步轴关系由 `motion.synchronous_axes` 写入。
- 任一新增表提供电机或采样限值时，默认采用 `checked`，所有新增表都要有限值且通过检查。缺少限值的编号见 `motion_check.unchecked_cams`。无任何限值时默认 `draft`。显式 `draft` 可以导出带超限报告的草稿。重复编号、非法坐标、存储超限、求解中止或无解都不会写出部分工程。
- `validation="offline_readback"` 表示文件结构与运动数据已在内存中回读。原生软件复验范围见[能力说明](NATIVE-CAPABILITIES.md#offline-communication-and-coordinate-cams)。
