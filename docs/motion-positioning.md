# Simple Motion 多轴插补与特殊定位

已有工程用 `configure_motion_project` 传入 `path`、`motion`，预览用 `preview=true`，保存用新的 `output_path`。新建工程时把同一份 `motion` 交给 `create_pcw_project` 或 `create_gx3_cam_project`。沿用与机型匹配的原生模板，定位行可从空表填写。Q 系列运动数据写在 QD77MS 的 PCW 内，R 系列写在 GX3 中所选 RD77GF4 模块内。无需预先录好相同指令或插补组。

- [通用示例](examples/motion-positioning.json) 是可直接传入的 `motion`，包含两轴直线、圆弧、两种切换、当前值更改、循环和条件跳转。
- [RD77GF4 示例](examples/motion-positioning-rd.json) 可单独使用，也可替换通用示例中的第 3、4 行。第 3 行用轴 1 和 2 画圆弧，轴 3 沿直线移动。第 4 行按 1、4、2、3 的顺序做四轴直线插补。
- 示例使用脉冲轴和原生整数单位。先用 `inspect_motion_project` 读取 `axis_parameters`、`positions`、`blocks` 和 `findings`，确认单位、限速及原有引用。见[运动工程配置](motion-project.md)。

## 一次编辑一组轴

`positions` 按基准轴 `axis` 和定位号 `number`（1–600）定位。下面的请求预览两轴增量圆弧。起点相对坐标为 (0, 0)，途经 (1000, 1000)，终点为 (2000, 0)。

```json
{
  "path": "D:/cams/line.gx3",
  "preview": true,
  "motion": {
    "positions": [
      {
        "axis": 1, "number": 20, "method": "arc_incremental_via",
        "address": 2000, "arc_address": 1000, "speed": 8000,
        "partners": [{"axis": 2, "address": 0, "arc_address": 1000}]
      }
    ]
  }
}
```

同号插补轴由基准轴管理，即使坐标全为零也保留占用关系。省略 `partners` 保持原组，可以单改速度或基准轴坐标。传入 `partners` 时按顺序给出完整的插补轴和所需字段，允许更换轴或改坐标。更换插补方法时显式指定新组。若同号行上已有独立动作或属于另一组，操作会被拒绝。

- `{"axis":1,"number":20,"speed":6000}` 修改整组的基准轴指令速度。
- `{"axis":1,"number":20,"method":"incremental","partners":[]}` 改为单轴增量直线，释放原插补轴。
- `{"axis":1,"number":20,"clear":true}` 清除整组。跳转、连续动作、块启动对它的引用也要处理。
- 可用 `axes=[1]` 读取基准轴及其 `partners`。单查插补轴时，该行带 `method="interpolation_axis"` 和 `reference_axis`。它不占用独立启动号，不能作为另一条指令提交。

## 方法与字段

方法名映射到原生控制方式 Da.2。同一方法按轴数选择对应编码。QD77MS2 可组成两轴运动，QD77MS4 的三、四轴插补从基准轴开始按轴号循环，例如基准轴 3 的四轴组依次传 4、1、2。QD77MS16 和 RD77GF4 按指定顺序配轴。参见 [QD77MS 定位手册第 489–492 页](https://dl.mitsubishielectric.com/dl/fa/document/manual/ssc/ib0300185/ib0300185l.pdf#page=489)和 [RD77GF 定位手册第 73–79 页](https://dl.mitsubishielectric.com/dl/fa/document/manual/ssc/ib0300247eng/ib0300247engl.pdf#page=73)。

| `method` | 基准轴 | `partners` 中每个元素除 `axis` 外的字段 |
| --- | --- | --- |
| `absolute`、`incremental`、`feed` | 绝对直线、增量直线、定长进给，传 `address` 和 `speed` | 0–3 个，各传 `address` |
| `forward`、`reverse` | 正、反向速度控制，传 `speed` | 0–3 个，各传正数 `speed` |
| `speed_position_forward`、`speed_position_reverse` | 正、反向速度转位置，传 `speed` 和非负 `address` | 单轴 |
| `position_speed_forward`、`position_speed_reverse` | 正、反向位置转速度，传 `speed` 和非负 `address` | 单轴 |
| `arc_absolute_via`、`arc_incremental_via` | 传终点 `address`、途经点 `arc_address` 和 `speed` | 1 个，传 `address` 和 `arc_address` |
| `arc_absolute_cw`、`arc_absolute_ccw`、`arc_incremental_cw`、`arc_incremental_ccw` | 顺时针或逆时针，`arc_address` 表示圆心，其他同上 | 1 个，传 `address` 和 `arc_address` |
| `helical_absolute_via`、`helical_incremental_via`、`helical_absolute_cw`、`helical_absolute_ccw`、`helical_incremental_cw`、`helical_incremental_ccw` | RD77GF4 三轴螺旋，圆弧平面用法同上 | 第 1 个传圆弧轴的 `address`、`arc_address`，第 2 个传直线轴的 `address`、`pitches`（0–999） |

绝对方式传地址，增量方式传相对起点的位移。圆弧平面不能用 degree，允许 mm 与 inch 配对。螺旋直线轴可用独立单位。运动行可选 `acceleration` 和 `deceleration`（组号 0–3）、`m_code`、`dwell_ms`。`pattern` 默认为 `end`，另有 `continue` 和 `continuous_path`。速度控制和位置转速度以 `end` 结束，定长进给、速度转位置和当前值更改不能用 `continuous_path`。

### 速度与时序

- `motion.axis_parameters[].interpolation_speed` 对应 Pr.20，0 合成速度，1 基准轴速度。四轴直线、四轴定长进给和多轴速度控制用基准轴速度，圆弧和螺旋用合成速度。连续运动的插补轴及顺序保持不变。
- RD77GF4 可在单条插补行上用 `interpolation_speed`（Da.29）覆盖，0 沿用 Pr.20，1 合成速度，2 基准轴速度。另有 `m_code_timing`（Da.27，0 沿用、1 WITH、2 AFTER），`degree_direction`（Da.28，0 沿用、1 右转、2 左转、3 最短路径）。参见 [RD77GF 定位数据](https://dl.mitsubishielectric.com/dl/fa/document/manual/ssc/ib0300247eng/ib0300247engl.pdf#page=564)。
- `speed=-1` 可在连续运动的直线、定长进给、圆弧或螺旋行沿用前段速度。首段和独立启动点应填正速度。速度控制和两类切换需明确指定速度。

### 控制流

| `method` | 字段及约束 |
| --- | --- |
| `address_change` | 用 `address` 更改当前值，可传 `m_code`、`pattern`。不传速度。 |
| `nop` | 直接转到下一行，不得放在第 600 行。 |
| `jump` | `jump_to` 指向已有定位号，不能指向 JUMP 或 NOP。`condition` 省略或为 0 时无条件跳转，1–10 引用条件表，条件不成立时执行下一行。默认 `pattern="continue"`。 |
| `loop`、`lend` | `loop` 设置 `repetitions`（1–65535），`lend` 结束循环。中间至少有一行，不嵌套，循环体不能提前结束。LEND 后需有后续行。 |

直接启动用块 0 的条件，经块启动用相应块的条件。对经块启动可达的条件跳转，工具检查这些块。未被块引用的条件跳转按块 0 检查。如果同一段还要直接启动，另行确认块 0 已配置相应条件。定位表的 LOOP/LEND 与块启动步骤的 FOR/NEXT 分开。参见 [QD77MS 特殊指令](https://dl.mitsubishielectric.com/dl/fa/document/manual/ssc/ib0300185/ib0300185l.pdf#page=595)和 [RD77GF 特殊指令](https://dl.mitsubishielectric.com/dl/fa/document/manual/ssc/ib0300247eng/ib0300247engl.pdf#page=147)。

QD77MS 的 `command_positions` 每指令生成轴 100 行，使用 `absolute`、`incremental`、`forward`、`reverse`、`speed_position_forward`、`speed_position_reverse`。参见[指令生成轴定位数据](https://dl.mitsubishielectric.com/dl/fa/document/manual/ssc/ib0300174/ib0300174n.pdf#page=79)。

保存回执中的 `offline_readback` 表示已解析写出的工程。检查范围包括同号占用、轴序、速度方式、部分几何错误、条件及启动引用。绝对圆弧的实际起点、切换信号、设备行程和各轴动态需要结合具体运行条件确认。
