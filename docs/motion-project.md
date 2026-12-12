# 在 PCW 和 GX3 中配置 Simple Motion 凸轮工程

QD77MS2/4/16 的 `.pcw` 与 RD77GF4 的 `.gx3` 共用一套 `motion` 参数。可以在新建凸轮时一次写入定位、块启动和同步关系，也可以保留现有凸轮，单独修改其余设置。所有文件操作都在本地完成。

## 从一个两轴例子开始

1. 准备[已初始化的模板](pcw-creation.md#准备一次模板)。使用模块内的 **pulse ×1** 轴。GX3 需要先在 GX Works3 打开一次模块扩展参数并保存。多模块时用 `module_member` 选择目标。PCW 选择有一个活动运动模块的工程。
2. 把[示例 JSON](examples/motion-project.json) 作为 `create_pcw_project` 或 `create_gx3_cam_project` 的参数。示例默认用本机模板，可加 `template_path` 指定绝对路径。`output_policy="preview"` 只在内存里生成和回读。
3. 查看 `motion.positions`、`motion.blocks`、`motion.synchronous_axes` 和 `motion.plc_interface`。轴 1 的定位 1 继续到 2，块 0 的两个启动点分别指向定位 1 和 3。块 1 等待条件 1。轴 2 以轴 1 为主轴，电子齿轮比为 3/2，使用 2 号凸轮，周期 1500，行程 400。示例预设标记检测数据，信号源由硬件决定，未指定。
4. 要保存示例，改用 `output_policy="draft"` 并给出同格式、尚不存在的绝对路径 `output_path`。需要按电机或采样约束决定是否输出时，补充相应约束并使用 [`checked`](pcw-creation.md)。确认 `published=true`。已有表时指定 `append=true` 并选空闲编号。
5. 用 `inspect_motion_project` 回读新文件。需要复核单张表的坐标、速度、加速度或跃度时，再用 `diagnose_cam_curve` 和 `cam_number`。

## 查看或修改已有工程

例如，向 `inspect_motion_project` 传入以下参数。PCW 同样使用 `path`。去掉 `sections` 可读取全部分组。

```json
{
  "path": "D:/cams/example.gx3",
  "axes": [1, 2],
  "sections": ["system", "axis_parameters", "positions", "blocks", "synchronous_axes", "cams", "plc_interface", "findings"],
  "first": 1,
  "count": 600
}
```

`axes` 在读取时筛选伺服轴和输出轴号。编码器与指令生成轴各自编号，按模块列出。`first` 和 `count` 选择定位号区间，默认 1–50，返回其中非空的行。下一页从 `next_position` 开始。凸轮清单、标记和 `findings` 属于整个模块。`findings` 报告每轴查到的首个定位或块错误，以及首个同步关系错误。修正后再读一次。

下面用 `configure_motion_project` 预览一次修改。保留示例工程的其他定位行、凸轮坐标和轴 2 的主轴绑定。

```json
{
  "path": "D:/cams/example.gx3",
  "preview": true,
  "motion": {
    "axis_parameters": [{"axis": 1, "acceleration_1_ms": 800}],
    "positions": [{"axis": 1, "number": 2, "speed": 9000}],
    "synchronous_axes": [{"axis": 2, "output_smoothing_ms": 30}]
  }
}
```

确认后去掉 `preview`，加上 `"output_path": "D:/cams/revised.gx3"`。`changed` 比较生成内容与输入，`published` 表示新文件是否已写出。修改回执按变更分组，定位仅列出本次修改后仍存在的行。检查全工程请再调用读取工具。两个保存入口都拒绝覆盖现有文件。

完整 MCP 直接调用上述工具。精简模式先用 `gxworks_discover(name="configure_motion_project")` 取得 `motion` 的字段、参数编号和范围，再根据 `via` 调用 `gxworks_read` 或 `gxworks_apply`。Python 入口位于 `application.bus_motion`，参数一致。

## 六个工程节点

| 原生节点 | 写入入口 | 编辑范围 |
|---|---|---|
| 系统设置 | `motion.system_path`、`amplifiers`、`marks` | 复制同型号驱动配置，切换已分配的 Q 系列指定放大器的虚拟轴，设置标记检测 |
| 参数 | `motion.axis_parameters` | 单位、电子齿轮、速度、加减速组、行程、间隙、到位、JOG、回原点等 |
| 定位数据 | `motion.positions` | 每轴 1–600，按行新建、局部修改或清除 |
| 块启动数据 | `motion.blocks` | 每轴 0–4，每块 50 个启动点、10 条条件，支持等待、同时启动、循环 |
| 同步控制参数 | `servo_inputs`、`encoder_inputs`、`command_axes`、`command_positions`、`synchronous_axes` | 伺服输入、编码器、指令生成轴、主辅轴、合成、齿轮、离合器、变速、平滑、相位和凸轮绑定 |
| 凸轮数据 | 创建工具的顶层 `cams` 或 `adjust_cam_curve` | 多张坐标表、101 型 CSV、约束求解、追加和指定表改写。[编号、容量与采样](pcw-creation.md) |

### 系统和标记检测

默认沿用模板的驱动配置。`system_path` 为同一文件格式、同一模块型号的原生工程绝对路径，GX3 可用 `system_member` 选择来源模块。此操作会替换目标模块**全部轴的驱动相关记录**，保留目标工程的 CPU、模块地址、外部网络组态、定位数据和凸轮。请预先在原生软件中完成所需硬件选型，确认来源对应实际轴顺序和机型。

已分配 MR-J4(W)-B(-RJ) 的 QD77MS 轴可用 `"amplifiers": [{"axis": 1, "virtual": true}]` 切换虚拟轴。RD77GF4 通过同型号配置导入，`system` 回读模块设置码。任意型号的放大器选型和外部网络拓扑仍需在原生软件中配置。

`marks` 按 `number` 编辑。QD77MS2/4 有 4 条，QD77MS16 和 RD77GF4 有 16 条。`compensation_us` 为时间补偿，`data_type`、`source_axis`、`buffer_address` 选择数据，`upper`、`lower` 设定检测范围，`mode_count` 的正数、零、负数分别指定次数、连续、环形记录。`{"number": 1, "clear": true}` 清除一条。

- QD77MS 用 `signal` 选择外部信号轴号，0 表示未选择。使用外部命令信号时核对该轴 `external_command`（Pr.42，标记检测用 4）、QD77MS16 的 `external_signal`（Pr.95）及 PLC 侧 Cd.8。见 [QD77MS 定位手册](https://dl.mitsubishielectric.com/dl/fa/document/manual/ssc/ib0300185/ib0300185k.pdf#page=853)。
- RD77GF4 用 `link_type` 选择 0、17、18、19、20，依次对应未选择、RX、RY、RWr、RWw。`link_number` 用整数，字软元件另有 `link_bit`。例如 `{"number":1,"link_type":19,"link_number":17,"link_bit":3,"edge":1,"data_type":2,"source_axis":1}` 对应 RWr 的 H0011、位 3、下降沿。见 [RD77GF 定位手册](https://dl.mitsubishielectric.com/dl/fa/document/manual/ssc/ib0300247eng/ib0300247engl.pdf#page=583)。

### 轴参数与定位

`axis_parameters` 每轴一项。创建时同一请求不能同时使用顶层 `axes` 简写和 `motion.axis_parameters`。`unit_code` 的 0–3 分别表示 mm、inch、degree、pulse。`unit_multiplier` 可设为 1、10、100、1000。位置、速度等按原生参数的整数单位填写。更改单位或倍率不会换算已有数值。

- `pulses_per_revolution`、`travel_per_revolution`、`bias_speed`、`speed_limit` 分别对应 Pr.2、3、7、8。`acceleration_ms` 和 `deceleration_ms` 是第 0 组，另有 `acceleration_1_ms` 至 `acceleration_3_ms` 和对应减速时间。
- `home_method` 在 QD77MS 可写 0、4、5、6、7、8，在 RD77GF4 可写 8。`creep_speed`、`home_retry`、`home_dog_distance`、`home_shift` 等按机型筛选。可先读取 `axis_parameters` 查看当前型号的字段。
- `positions` 以 `axis`、`number` 定位。直线用 `absolute` 或 `incremental`，定长进给用 `feed`。通过基准轴的 `partners` 配置多轴直线、定长进给、速度控制、双轴圆弧和 RD77GF4 三轴螺旋。两种速度位置切换、当前值更改、NOP、JUMP、LOOP、LEND 也可按行编辑。见[方法、配轴与速度约束](motion-positioning.md)和[请求示例](examples/motion-positioning.json)。
- `{"axis":1,"number":3,"clear":true}` 清除基准轴定位和关联插补数据，需同时解除对它的引用。回读中的 `interpolation_axis` 通过 `reference_axis` 指向基准轴。未识别的控制码保留数字。

### 块启动

`steps` 一次替换该块全部启动点，省略则保留，`[]` 清空启动点。`[1,3]` 表示依次启动定位 1 和 3。对象形式可设 `position`、`start`、`parameter`、`more`。默认最后一步结束。`start` 可取 `normal`、`condition`、`wait`、`simultaneous`、`for`、`for_condition`、`next`。循环需在同一序列内配对，`for` 要明确给出次数，0 表示无限循环。

`conditions` 按编号替换单条，独立于启动点。`parameter` 用于引用条件号。`target` 为 1、2 时按 X、Y 位判断，`operator` 为 7 或 8。3、4 指 16、32 位缓冲存储器，使用 `address`、`operator` 1–6 和 `p1`，范围判断还要 `p2`。同时启动用 `{"number":1,"simultaneous":[{"axis":2,"position":10}]}` 指定另外 1–3 个轴的已有定位号。删除条件用 `{"number":1,"clear":true}`。工具检查启动点、条件号和跨轴定位引用。

### 同步控制与 PLC 接口

`cams[].sync` 约束曲线的同步区间。控制器的跟随关系写在 `motion.synchronous_axes`。输出轴用 `axis` 指定。`main_axis`、`secondary_axis`、`auxiliary_axis` 均按下表选择输入，0 表示未选。新增第二主轴或辅助轴默认按加法合成。

| 输入编号 | 配置与含义 |
|---|---|
| 1 至模块轴数 | 伺服输入。可用 `servo_inputs` 设置来源、平滑和补偿。新绑定会将尚未启用的伺服输入设为 Pr.300 = 1，显式禁用与绑定冲突会报错。 |
| 801–804 | 同步编码器 1–4。`encoder_inputs` 的 `axis` 填 1–4，`encoder_type` 为 201 时经 CPU 输入，101 起经对应伺服放大器输入。QD77MS 另有 1 增量式输入。RD77GF4 的 301 链接软元件输入须已在原生软件配置。 |
| 201 至 200 加可用指令生成轴数 | QD77MS 指令生成轴。模板要有该轴的参数与定位记录。按型号最多 2、4、8 轴。`command_axes` 设置启用、单位、限速、加减速及周期，`command_positions` 每轴单独编号 1–100。可用绝对、增量、正反向速度控制和正反向速度转位置。 |

例如，给上面的两轴工程换一个主输入。下面的 `motion` 设置把编码器 1 绑定给输出轴 2。`encoder_type=201` 是 Pr.320 的 CPU 来源，`main_axis=801` 是 Pr.400 的编码器编号。`resolution` 对应 Pr.329，需要工程已有分辨率表。该参数与 `cycle_length`、凸轮周期各自独立。CPU 侧计数值需由 PLC 提供。

```json
{
  "encoder_inputs": [
    {"axis": 1, "encoder_type": 201, "resolution": 8192, "unit_code": 3,
     "numerator": 3, "denominator": 2, "cycle_length": 2400,
     "smoothing_ms": 40, "phase_advance_us": -45, "phase_filter_ms": 25}
  ],
  "synchronous_axes": [{"axis": 2, "main_axis": 801, "cam_number": 2}]
}
```

若使用有指令生成轴记录的 PCW，可改用以下 `motion`。这里的 `main_axis=201` 指第 1 指令生成轴。它的两条定位数据与伺服轴 1 的定位表分开存放。参见 [QD77MS 指令生成轴](https://dl.mitsubishielectric.com/dl/fa/document/manual/ssc/ib0300174/ib0300174n.pdf#page=79)、[QD77MS 编码器](https://dl.mitsubishielectric.com/dl/fa/document/manual/ssc/ib0300174/ib0300174n.pdf#page=101) 和 [RD77GF 编码器](https://dl.mitsubishielectric.com/dl/fa/document/manual/ssc/ib0300249eng/ib0300249engj.pdf#page=50)。

```json
{
  "command_axes": [
    {"axis": 1, "enabled": 1, "cycle_length": 4369,
     "speed_limit": 123456, "acceleration_ms": 450, "deceleration_ms": 670}
  ],
  "command_positions": [
    {"axis": 1, "number": 1, "method": "absolute", "address": 2222, "speed": 13000, "pattern": "continue"},
    {"axis": 1, "number": 2, "method": "incremental", "address": -2222, "speed": 5000}
  ],
  "synchronous_axes": [{"axis": 2, "main_axis": 201, "cam_number": 2}]
}
```

`gear_numerator` 和 `gear_denominator` 指定主轴齿轮比。主轴有 `clutch_mode`、`clutch_off_mode`、接合与分离地址等字段，辅助轴用 `auxiliary_` 前缀。`speed_change_` 组控制变速，`cam_phase_advance_us`、`cam_phase_filter_ms`、`output_smoothing_ms` 设置相位与平滑。绑定 pulse/pulse 坐标表时自动填入周期和行程，检查轴单位、周期、凸轮号、有效输入和循环依赖。绑定已有行程比表时需明确给出 `cycle_length`、`stroke`。参见 [QD77MS 同步手册](https://dl.mitsubishielectric.com/dl/fa/document/manual/ssc/ib0300174/ib0300174n.pdf#page=139) 与 [RD77GF 同步手册](https://dl.mitsubishielectric.com/dl/fa/document/manual/ssc/ib0300249eng/ib0300249engj.pdf#page=180)。

`plc_interface` 返回模块相对字地址、同步控制位号、已有定位号和块启动候选值。`cd3_word`、`cd4_word` 是地址，块内的 `cd3_value`、`cd4_points` 是对应选择值。工具不会写入在线模块或替工程生成现场联锁。`findings=[]` 表示所查引用和数值未见异常。伺服方向、接线、行程保护和实际运动需要结合设备验证。
