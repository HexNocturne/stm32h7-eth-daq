# EtherDAQ · 六层百兆以太网采集板 Rev B

旋转板载 RV1，STM32H743ZIT6 用 ADC1 采样，数据通过 LAN8742A 和带变压器的 HR911105A 送到局域网。浏览器直接打开板上网页即可看电压、原始码和最近 30 秒的曲线。适合单板、单路、慢变化信号的台架验证。

**Rev B 已完成本地投板前验证，暂停整板代贴。** U1 锁定 C114408 STM32H743ZIT6，硅版本 V。2026-12-14 11:53 的商城及国内 SMT 快照均为零，未锁料。另须确认差分控阻和两处盘中孔填孔盖帽。尚未下单或实测。

[Rev A / B 仿真对比与验收条件](ENGINEERING.md) · [投板交接单](fabrication/ORDER.md) · [Gerber](fabrication/gerber.zip) · [SMT BOM](assembly/BOM.csv) · [CPL](assembly/CPL.csv)

![整板斜视图](previews/assembly-oblique.png)

[原理图预览](previews/schematic.svg) · [嘉立创 EDA 工程](eda/EtherDAQ.eprj3) · [PCB](eda/pcb/EtherDAQ.epcb2) · [烧录文件](firmware/dist/etherdaq.bin) · [验证记录](verification/)

## 接线与上板

| 位号 | 接法与检查 |
| --- | --- |
| J2 | 1 为外部稳压 3.3 V，2 为 GND。无输入稳压、反接保护或 PoE。禁止接 5 V。 |
| J3 | 单排 2.54 mm，1 为 VTref，2 SWDIO，3 GND，4 SWCLK，5 NRST。调试器只检测板端电压，由 J2 供电。 |
| J1 | RJ45 接电脑或同网段交换机。内置 LED 引脚留空，通过电脑网口或交换机检查协商速率。 |
| RV1 | 200 Ω 多圈电位器在 VDDA 和地之间分压。先调到中点，再缓慢调到两端。板上未引出外部传感器输入。 |

1. 断电检查 J2 极性、对地阻值、U1/U2 首脚、J1 定位柱和焊点。用限流电源上电，确认 3V3、VDDA、PHY_A，检查 U1 两个 VCAP 与 U2 VDDCR。异常发热或电流异常立即断电。
2. 用 ST-Link 通过 SWD 将 [etherdaq.bin](firmware/dist/etherdaq.bin) 写到 **0x08000000**，校验后复位。测量 Y1、PA1 与 PHY 时钟输入，确认 50 MHz。PB0 在初始化时拉低 PHY 复位 30 ms，释放后再等待 30 ms。
3. 电脑有线网卡使用空闲地址，例如 `192.168.10.10/24`。板端固定 `192.168.10.42/24`，无默认网关或 DHCP。确认 100 Mb/s 全双工协商后，打开 `http://192.168.10.42/`。HTTP 无鉴权，限可信测试网段。多板同时使用前请为各板分配不同地址。
4. 访问 `curl --max-time 3 http://192.168.10.42/api/sample`，检查批次号推进。旋转 RV1，比较页面与万用表在 C23 两端的读数，记录低、中、高三点的偏差和静止抖动。拔插网线，观察中断提示和曲线恢复。记录长时丢包和复位重连结果。

### 采样和网络行为

[固件](firmware/src/main.rs) 使用 Rust 与 Embassy，MCU 用内部 HSI。软件定时目标约 1 kS/s，16 位转换，每 50 个样本取一次四舍五入平均。HTTP 返回最新一批，页面每次请求结束约 250 ms 后再拉取。没有逐样本流传输、硬实时采样保证或持久化。以太网 DMA 队列位于 AXI SRAM，本次 ELF 中起址为 `0x24002778`，未开启 D-cache。

```json
{"seq":17,"raw":32768,"mv":1650,"pp":14,"std_uv":161,"gap_us":1012,"rev_id":8195}
```

`seq` 为 16 位批次号，65535 后回到 0。`raw` 为该批平均码，`mv` 按标称 3300 mV 计算。VREF+ 与 RV1 共用 VDDA，读数反映分压比。16 位指转换分辨率，实际精度和噪声需要校准测量。RV1 分压电流约 16.5 mA。R1 为 22 Ω，C23 为 4.7 µF。标称中点源阻抗为 72 Ω，时间常数 338.4 µs，截止频率约 470 Hz。理想满量程阶跃稳定至半个最低有效位约需 3.99 ms。

上方 JSON 是接口示例。每批返回峰峰值 `pp`（LSB）、批内总体标准差 `std_uv`（按标称电压折算，µV）、软件采样开始间隔最大值 `gap_us` 和硅版本 `rev_id`。8195 即 0x2003。若网页显示“复核”，请先核对 MCU 版本。转动电位器时标准差包含输入变化。

## 硬件与约束

| 功能 | 连接 |
| --- | --- |
| U1 | STM32H743ZIT6，LQFP-144，两个独立 2.2 µF VCAP 电容，PA13/PA14 用于 SWD |
| 采样 | PC0 / ADC1_INP10，VDDA 通过磁珠 L1 供电 |
| 时钟和管理 | Y1 经 R13、R14 两个 22 Ω 支路到 PA1 和 U2.5。PA2 MDIO、PC1 MDC、PB0 PHY_RST |
| RMII | PB11 TX_EN、PB12 TXD0、PB13 TXD1、PA7 CRS_DV、PC4 RXD0、PC5 RXD1 |
| U2 | LAN8742A-CZ-TR，PHY 地址 0，MODE[2:0] 为 111，自动协商。nINTSEL 拉高选择参考时钟输入，REGOFF 拉低启用内部稳压，RBIAS 12.1 kΩ |
| 线缆接口 | J1 的 1/2 接 TX±，3/6 接 RX±，4/5 中心抽头与四个 49.9 Ω 端接电阻接 PHY_A。L2 磁珠隔离 PHY 模拟电源。8 和屏蔽脚接板地 |

引脚和模式依据 [ST 数据手册](https://www.st.com/resource/en/datasheet/stm32h743zi.pdf#page=58) 与 [Microchip 数据手册](https://ww1.microchip.com/downloads/en/DeviceDoc/DS_LAN8742_00001989A.pdf#page=53)。完整逐脚约束见 [intent.json](acceptance/intent.json)。

板框 66 × 76 mm，六层依次为顶层信号、GND、3V3、分区供电 PHY_A / VDDA、GND、底层信号。标称 1.60 mm，外铜 1 oz，内铜 0.5 oz。介质厚度依次为 0.125、0.210、0.790、0.210、0.125 mm，模型 Dk 取 4.2。两个外层各有相邻地平面，实际层压参数需由板厂确认。

| [接口分组](acceptance/groups.json) | 组内最大铜长差 mm | 工程上限 mm |
| --- | ---: | ---: |
| MDI TX | 0.000003 | 0.5 |
| MDI RX | 0.0084 | 0.5 |
| RMII TX | 3.229 | 10 |
| RMII RX | 5.398 | 10 |
| 参考时钟两支路 | 1.185 | 4 |

[原生走线读回](verification/groups.json) 覆盖 17 个网络。MDI 全程顶层、无过孔。铜长为包含端接支路的 XY 中心线总长，不计封装和垂直孔壁。以上差值用于布线筛查，时序仍需结合器件延迟和信号边沿验证。

## 投板前复核

- [RMII 时序](verification/engineering.json) 计入 0.5 ns 综合余量后，硅版本 V 最小建立和保持余量分别为 2.278 ns、0.589 ns。硅版本 Y 最小保持余量为负，本版不接受。
- [信号完整性](verification/si.json) 未检出已知超限段，非平行段、过孔和部分参考面仍未完整建模。MDI 线宽 0.1825 mm，目标 100 Ω ±10%。压合压力角存在越界，需板厂确认。
- [参考面](verification/reference.json) 检查保留同一 RJ45 首脚引出处的两条提示。已按最终 Gerber 验证，合并余量区没有超出该焊盘自身避空。完整边界与回流仿真见 [工程分析](ENGINEERING.md)。
- U2.25 在 [顶层钢网](verification/stencil.json) 上开 2 × 2 个 1.00 mm 方窗，筋宽 0.20 mm，边距 0.15 mm，覆盖率 64%。与 4dfaa2c 逐层比较，变化仅在该焊盘内。仍须确认两处盘中孔树脂填平和电镀盖帽。
- [ERC](verification/erc.json) 从两组 60 位降至 0。按 EDA 系统库规范化 [20 种器件](assembly/catalog.json) 的封装名、数值、厂商和采购字段。无独立数值的器件显示完整型号。保留项目符号、焊盘几何、引脚和坐标，原封装名存入 `Project Land Pattern`。系统库同名封装可能采用不同方向，勿以更新封装方式重新同步。

## 制造与装配资料

- 保留整个 [eda](eda/) 目录，在嘉立创 EDA 专业版打开 `EtherDAQ.eprj3`。原理图和 PCB 由内置 CLI 4.1.128 验证。[原生 DRC](verification/drc.json) 为 0，[网表](verification/intent.json) 两侧均匹配 60 个器件、302 个引脚。
- [Gerber 与钻孔](fabrication/gerber.zip) 配套 [IPC-D-356](fabrication/board.356)。[独立生产文件 DFM](verification/dfm.json) 检查通过，覆盖 33 个网络、453 个测试点及 150/150 个过孔。钻孔解析保留两条 G90 表头提示。工厂审单仍需单独完成。
- [SMT BOM](assembly/BOM.csv) 与 [CPL](assembly/CPL.csv) 包含 16 种料、56 个顶贴位。J1、J2、J3 和 RV1 见 [通孔装配表](assembly/through-hole.csv)。原始全板导出为 native-BOM.tsv、native-CPL.tsv。已[核对三次导出](verification/cross-check.json)的图形、钻孔和 IPC 记录。CLI 会话、时间与压缩包元数据会影响原始哈希。
- [丝印](verification/silkscreen.json) 与 [实装遮挡和方向](verification/assembly-silkscreen.json) 检查通过。下图为基于坐标和生产文件的渲染，非实拍。J1 使用商城模型，Y1 按外形近似，U2 采用相近的 4 mm 封装三维模型，实际焊盘以 PCB 为准。[模型清单](previews/placement-models.json) 记录来源。部分封装和模型适配自 KiCad 10 官方库，遵循其 CC BY-SA 4.0 及设计例外条款。

| 正面 | 背面 |
| --- | --- |
| ![顶面](previews/assembly-top.png) | ![底面](previews/assembly-bottom.png) |

## 复现

在仓库根目录运行以下命令。固件已用 Rust 1.92.0 构建。Python 3.9+ 与 Node.js 可通过 [SHA-256 清单](verification/sha256.json) 和本地测试核对已导出文件、固件引脚、向量表和网页逻辑。板上运行结果需另测。

```sh
python3 tools/verify.py
node tools/dashboard.test.mjs
cd firmware
rustup target add thumbv7em-none-eabihf
cargo fmt --check
mkdir -p target
rustc --edition=2021 --test src/batch.rs -o target/batch-test && ./target/batch-test
cargo clippy --locked --release -- -D warnings
cargo build --locked --release
arm-none-eabi-objcopy -O binary target/thumbv7em-none-eabihf/release/etherdaq dist/etherdaq.bin
```

如需重算生产铜形，按 [jlc-pcb-cli](https://github.com/HexNocturne/jlc-pcb-cli) 安装 CAM 依赖，在项目根目录执行以下命令。第二条命令要求 EDA CLI 会话已打开本工程 PCB。复核时保留原始报告，并对改版工程重新导出生产资料。

```sh
skill="$HOME/.codex/skills/jlc-pcb-cli"
python3 tools/reference.py --skill "$skill"
python3 "$skill/scripts/check-route-groups.py" --cli "$eda_cli" --session "$session_id" --spec acceptance/groups.json --out measured.json
```

在仓库根目录复算 [RMII、阻抗、回流和 ADC](verification/interface.json)，并与原版钢网作差。请指定本机嘉立创专业版 CLI 的路径，使用空的仿真输出目录。

```sh
baseline=$(mktemp -d)
git archive 4dfaa2c fabrication | tar -x -C "$baseline"
python3 tools/stencil.py --skill "$skill" --baseline "$baseline/fabrication" --current fabrication --out "$baseline/windows.json"
python3 "$skill/scripts/check-interface.py" --cli "$eda_cli" --project "$PWD/eda/EtherDAQ.eprj3" --config "$PWD/acceptance/interface.json" --out "$baseline/simulation"
```
