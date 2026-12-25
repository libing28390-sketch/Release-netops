# Nexora RackVision 3D 资产、独立厂商外观与全量 Slot 统一规范（v3.1）

> **文档状态**：v3.1 — **Phase 0–5 全阶段已验收闭环（2026-12-25）**  
> **适用范围**：Blender 5.3.1 源工程建模、PBR 贴图烘焙、2D 正反图与缩略图自动出图、glTF 2.0 (`.glb`) 导出、`assets/catalog/` 资产目录、`backend/services/rack_asset_resolver.py` 解析器及 `src/pages/RackManagement/` 3D/2D 渲染与装配层。  
> **取代对象**：旧版 Three.js 离线拼接脚本 [build-rackvision-v2-glbs.mjs](../../scripts/build-rackvision-v2-glbs.mjs)（`rackvision_spec: "v2_yup_merged"`）及离线演示目录 [public/assets/3d/modular_demo/](../../public/assets/3d/modular_demo)（`schema_version: "1.1"`, `+Z up / +Y front`）。

---

## 1. 四项核心架构原则（不可妥协）

1. **全领域独立厂商外观**：不仅网络设备（交换机、路由器、防火墙、无线 AC），**服务器 / 存储、机架式 UPS、机房级大件（塔式 UPS、电池柜、精密空调 CRAC、列间空调 InRow、列头柜 PDF、配电柜 PDU、ODF 配线柜）**均按厂商真实工业语言独立建模，禁止只改颜色或贴标复用同一白模。
2. **全量 Slot / FRU 模块化**：凡具备物理插槽、托架、板卡、模块或活动部件的设备（框式核心交换机/路由器、盒式扩展上联槽、服务器/存储盘位与 PSU/PCIe/刀片、机房塔式 UPS 功率模块、ODF 抽拉托盘与芯位、机柜门扇/风扇/0U PDU、配线架/安全设备扩展槽），均采用 **“宿主空框 + 锚点（Anchor）+ 独立可插拔 FRU 模块”** 的数据驱动装配架构。
3. **全量机柜规格原生建模**：覆盖 [asset_registry.json](../../assets/catalog/asset_registry.json) 中登记的全部 **7 种机柜规格**，严禁通过非均匀缩放拉伸 `42U 600×1000` 冒充 `800` 宽、`1200` 深、`47U` 或开放式机架。
4. **数据诚实、离线可用与向后兼容**：
   - 未取得官方文档或实物图纸的尺寸、槽位方向必须标注 `dimension_status: "pending_verification"`，不得凭猜测伪造精确机械参数；
   - 运行时对未知槽位/未采集硬件状态显式展示空槽盲板或 `unknown` 态，绝不伪造业务指标或端口灯状态；
   - 全流程满足 **内网/离线私有化部署**（零外网 CDN 解码器依赖），并确保与现行 `GLTFExporter` 整机房/楼栋导出及目录校验脚本兼容。

---

## 2. 坐标系、单位、缩放、原点与特殊安装契约

### 2.1 统一坐标与导出设置

| 空间 | 上方向 | 正面方向 | 单位 | 备注 |
| :--- | :--- | :--- | :--- | :--- |
| **Blender 源工程** | `+Z` | `-Y` | `METRIC`, `scale_length = 1.0` (1m) | 导出前全部对象必须 `Apply Rotation & Scale` |
| **glTF 2.0 (`.glb`) 产物** | **`+Y`** | **`+Z`** | **米（m）** | 导出器启用 `export_yup=True` |
| **机房 / 楼栋 3D 场景** | `+Y` | `+Z` | **1 unit = 1 m** | 直接挂载 GLB，禁止非均匀缩放 |
| **单柜 3D 场景（RackScene）** | `+Y` | `+Z` | **1 unit = 1 dm (0.1 m)** | 参见 [rackViewModel.ts](../../src/pages/RackManagement/adapters/rackViewModel.ts)（`U_HEIGHT_3D = 0.4445`），挂载 GLB 时统一施加 `scale = 10` |

> **关键修复**：废除 `modular_demo/` 中独立的 `+Z up / +Y front / BOTTOM_FRONT_CENTER` 坐标系，全部模块化资产与宿主资产统一使用 `+Y up / +Z front`。

### 2.2 五类原点基准（`mount_reference`）

| 资产类型 | `mount_reference` | X / Z 原点 | Y 原点 | 典型说明 |
| :--- | :--- | :--- | :--- | :--- |
| **机柜本体** | `"rack_u1_floor"` | 柜体几何中心 | **U1 安装底面 `Y = 0.000m`** | 脚轮/支脚下探至 `Y = -0.108m`（写入 `extras.floorOffsetY`）；若某柜型脚高不同，场景按该字段对齐地面 |
| **全深机柜设备**（≥600mm） | `"center_full_depth"` | 几何中心 | 几何中心（`±H/2`） | 前后导轨安装面固定 `Z = ±0.420m`（`extras.railFaceZ = 0.420`）；19" 挂耳外宽 `0.4826m`，机身主体宽 `0.440–0.442m` |
| **前/后挂短深设备**（配线架、盲板、理线架、短深盒式） | `"front_rail"` / `"rear_rail"` | 机身水平居中 | 垂直居中 | **挂耳内贴面严格对齐 `Z = +0.420m`（后装时旋转 `Y=180°` 自然贴齐 `-0.420m`）**，机身沿 `-Z`（向柜内）伸展，前端面板/拉手允许前探至 `+0.435–0.447m`；**禁止按 840mm 深度比例拉伸短深设备** |
| **机房大件 / MEP / 建筑构件** | `"floor"` / `"wall"` | 底座投影中心（挂墙件后贴面 `Z = 0.000m`） | **落地底面 `Y = 0.000m`**（挂墙件垂直居中） | `+Z` 为正面（HMI 屏 / 检修门 / 冷通道面）；`wall` 类型必须绑定墙体层显隐 |
| **可插拔 FRU 模块 & 接头 Prefab** | `"anchor_origin"` | 与宿主锚点重合 | 与宿主锚点重合 | 模块锁止面/插接基准面对齐锚点原点，外露面板朝 `+Z`（背板模块朝宿主局部 `-Z`），零旋转零缩放挂载 |

### 2.3 U 位公差与特殊安装规则（双面共 U / 半宽并排）

- 标准 `1U = 0.04445m (44.45mm)`；标称外高 `heightU × 0.04445m - 0.0009m`（保留 `0.9mm` 装配间隙）；
- 19" 安装孔中心距：`0.465m`（`±0.2325m`），挂耳外宽 `0.4826m`（`±0.2413m`）；包围盒容差 `±0.001m`；
- **前后双面共 U（`face === 'front'` 与 `face === 'rear'` 同占一 U）**：两台设备均必须声明真实机身深度 `depthM`（满足 `frontDepthM + rearDepthM <= 0.800m`，预留 ≥40mm 柜内走线/散热余量），前端按 `front_rail` 挂接并旋转 `180°` 渲染后装件，严禁默认全深穿模；
- **1U 半宽设备（`widthClass: "half_width"`）**：机身宽 `≤ 0.215m`，原点仍居自身中心，可配合 `1U` 固定托盘或双联挂耳套件在左右槽位（`x = ±0.110m`）并排挂载。

---

## 3. 目录结构、命名体系、缓存策略与 glTF 元数据契约

### 3.1 目录规范与仓库治理边界

```text
assets/
├── source/blender/                  # 【严禁直接提交进 Git 主仓】走独立归档或 Git LFS
│   ├── lib/                         # 跨资产共享标准件与 PBR 材质库
│   │   ├── pbr_materials.blend      # 阳极氧化铝、喷塑钢板、镀锌钢、玻璃、橡胶、铜排等母材质
│   │   ├── connectors.blend         # RJ45/SFP+/QSFP28/QSFP-DD/OSFP/LC/SC/MPO/C13/C19/Console
│   │   ├── cables_optics.blend      # 对应 cables_optics.json 34 项接头与光模块 Prefab
│   │   ├── fasteners_and_fans.blend # M6 方螺母螺钉、Torx、热插拔拉手、曲面扇叶风机、护网
│   │   ├── cabinet_parts.blend      # 脚轮、铰链、门锁、0U PDU 条、毛刷条、梳线齿
│   │   └── facility_parts.blend     # 工业 HMI 框、压力表、断路器、急停按钮、防撞护角、接地排
│   ├── racks/                       # 7 款全量机柜与子件
│   ├── network/                     # switches/ routers/ wireless/（下按厂商分目录）+ fru/
│   ├── compute/                     # server/ storage/ blade/
│   ├── security/                    # firewall/ adc/ tap_npb/ console_server/
│   ├── power_rack/                  # ups_rack/ battery_pack/ pdu_rack/ ats_sts/
│   ├── accessories/                 # patch_panel/ odf_rack/ cable_manager/ blank/ shelf/ kvm/ sensors/
│   ├── room_facilities/             # ups/ battery/ crac_perimeter/ crac_inrow/ pdf/ pdu/ odf/ trays/ arch/
│   ├── mep/                         # 消防钢瓶、喷头、烟温感、EXIT、警示牌、漏水/MEB 箱、灭火器
│   └── building/                    # rooftop_hvac/ entrance_canopy/ riser_shaft/
├── catalog/
│   ├── catalog_manifest.json        # 扩展支持 v3 多表统计与校验版本
│   ├── asset_registry.json          # 资产总目录（扩展 Slot/LOD/版本/缩略图/气流字段）
│   ├── fru_catalog.json             # 新增：全部可插拔 FRU 模块与兼容宿主清单
│   ├── cables_optics.json           # 既有 34 项跳线/光模块/电源线目录（接入 Prefab 映射）
│   └── model_mapping.json           # 厂商/型号 → asset_key 映射表
└── build/glb/                       # 本地构建与 CI 校验镜像（与 public/assets/3d/ 字节一致）

public/
├── assets/3d/                       # 运行期 WebGL 静态资源（含可选 lod1/ lod2/ 与 thumbnails/）
│   ├── *.glb                        # LOD0 主资产 + FRU + 机房设施 + 建筑件
│   ├── lod1/*.glb                   # 机房中景简化资产（≤30 柜）
│   ├── lod2/*.glb                   # 百柜/楼栋 InstancedMesh 极简代理
│   └── thumbnails/                  # 自动正交渲染产物：<asset_key>_{front,rear,thumb}.webp
└── decoders/                        # 离线解码器预留位（默认为空；若未来启用压缩必须本地打包）

scripts/blender/                     # 模块化 bpy 建模、烘焙、出图、导出与校验脚本
```

### 3.2 命名规范与浏览器缓存失效策略

- 文件名与 `asset_key` 严格一致：全小写 `snake_case`，禁止空格/中文/大写；
  - 宿主资产：`<vendor>_<family_or_role>_<form_or_spec>[_<variant>].glb`
  - FRU 模块：`fru_<vendor_or_std>_<kind>_<spec>.glb`
  - 接头/光模块 Prefab：`optic_<spec>.glb` / `plug_<spec>.glb`
  - 机柜：`rack_<u_count>u_<w>x<d>.glb`（及 `rack_42u_open_frame.glb`）
  - LOD 变体：`lod1/<asset_key>.glb`、`lod2/<asset_key>.glb`
- **缓存失效（Cache Busting）**：`asset_registry.json` 与 `fru_catalog.json` 每条资产维护 `asset_version`（语义版本或构建短哈希 `sha1[:8]`）；后端返回 `asset_url` 及前端静态常量统一附带 `?v=<asset_version>`（仿照 [BuildingArchitecture.tsx](../../src/pages/RackManagement/components/BuildingArchitecture.tsx#L321)），彻底避免覆盖同名 `.glb` 后浏览器或 `useGLTF` 命中旧缓存。

### 3.3 节点层级与前缀规范

每个 GLB **必须**包含唯一顶层 Empty 节点 `NEXORA_ASSET_ROOT`，所有网格、锚点与活动子部件为其子孙节点：

| 前缀 / 名称 | Blender 类型 | 用途与约束 |
| :--- | :--- | :--- |
| `NEXORA_ASSET_ROOT` | Empty | 唯一根节点，单位变换 |
| `GEO_<part>` | Mesh | 静态结构合并网格（按共享 PBR 材质合批；复杂装饰件标记 `extras.raycastSkip = true`） |
| `PROXY_PICK` | Mesh（可选） | 极简不可见外包络碰撞/拾取代理盒（12 三角面），替代高密端口网格承接鼠标 Hover/Click |
| `HINGE_<part>` | Empty / Mesh | 可开合门扇/盖板，**原点位于真实铰链转轴中心**，绕 `Y` 轴旋转开合 |
| `DRAWER_<part>` | Empty / Mesh | 可抽拉托盘/KVM/ODF 子框，默认收回位置，沿 **`+Z`** 轴滑出，带 `extras.maxPullM` |
| `ROT_FAN_<id>` | Empty / Mesh | 可旋转风机叶轮（供高画质模式下低开销转动） |
| `SLOT_<SLOT_ID>_ANCHOR` | Empty | 可插拔 FRU 插入锚点（如 `SLOT_01_ANCHOR`、`MPU_A_ANCHOR`、`PSU_1_ANCHOR`、`DRIVE_BAY_01_ANCHOR`、`ODF_TRAY_01_ANCHOR`、`PWR_MOD_01_ANCHOR`） |
| `PORT_ANCHOR_<FACE>_<SLOT>_<PORT>` | Empty | 物理业务/管理口跳线插接中心点（`FACE`: `FRONT`/`REAR`），`+Z` 朝外法线方向 |
| `POWER_INLET_<PSU_ID>_ANCHOR` | Empty | **供电线插接锚点**（取代硬编码 `-1.77 / +1.33`），携带 `inlet_type` 与 `feed_preference` |
| `STACK_PORT_<ID>_ANCHOR` | Empty | **专有背板堆叠口锚点**（如 Cisco StackWise），供同柜/跨柜堆叠线精确连接 |
| `PORT_LED_<SLOT>_<PORT>[_<A\|B>]` | Mesh | 端口链路/速率指示灯导光透镜；**严禁重名**，必须携带正确 `slot`/`port_index` |
| `STATUS_LED_<CHANNEL>[_<ID>]` | Mesh | 整机或单个 FRU 模块状态灯（如 `STATUS_LED_PWR_PSU1`、`STATUS_LED_FAN_FAN2`、`STATUS_LED_DISK_03`）；**严禁重名** |
| `HMI_SCREEN_<ID>` | Mesh (Quad) | 独立矩形屏面，UV `[0,1]` 正向朝外不镜像，供前端贴动态 CanvasTexture |
| `BADGE_PLATE_<ID>` / `STACK_BADGE_PLATE` | Mesh (Quad) | 独立品牌/型号铭牌及堆叠成员角标（`M1 Master`）贴片区，UV `[0,1]` 正向朝外 |

### 3.4 必需 `extras` 字段契约

#### (a) `scenes[0].extras`（资产级）

```json
{
  "nexoraAssetSpec": "3.1",
  "assetKey": "cisco_c9407r_chassis_10u",
  "assetVersion": "3.1.0-a1b2c3d4",
  "vendor": "cisco",
  "family": "Catalyst 9400",
  "category": "network_chassis",
  "lodTier": "LOD0",
  "heightU": 10,
  "widthClass": "full_19in",
  "dimensionsM": [0.4826, 0.4436, 0.460],
  "mountReference": "front_rail",
  "railFaceZ": 0.420,
  "floorOffsetY": 0.0,
  "airflowDirection": "side_to_side",
  "dimensionStatus": "verified_official",
  "focusZones": {
    "leds":   { "center": [-0.18, 0.04, 0.435], "face": "front", "distanceM": 0.14 },
    "ports":  { "center": [0.00,  0.00, 0.435], "face": "front", "distanceM": 0.28 },
    "uplinks":{ "center": [0.16, -0.06, 0.435], "face": "front", "distanceM": 0.16 },
    "psu":    { "center": [0.00, -0.17, 0.435], "face": "front", "distanceM": 0.24 }
  },
  "rackvisionSilkscreen": [-0.143, 0.212, 0.435, 0.120, 0.010]
}
```
> - `airflowDirection` 枚举：`front_to_back` | `back_to_front` | `side_to_side` | `downflow` | `upflow` | `none`；
> - `focusZones` 供 [Rack3D/index.tsx](../../src/pages/RackManagement/Rack3D/index.tsx#L416-L424) 的微距按钮优先读取（不再硬编码假设电源一定在背面、灯一定在左侧）；
> - 保留 `rackvisionSilkscreen` 平滑兼容现行 [RackDeviceItem.tsx](../../src/pages/RackManagement/Rack3D/RackDeviceItem.tsx)。

#### (b) `SLOT_*_ANCHOR.extras`（槽位级）

```json
{
  "component_type": "slot_anchor",
  "slot_id": "SLOT_03",
  "slot_number": 3,
  "slot_kind": "mpu",
  "orientation": "horizontal",
  "connection_face": "front",
  "slot_dims_m": [0.398, 0.044, 0.360],
  "accepted_fru_types": ["cisco_c9400_sup"],
  "default_fru_key": "fru_cisco_c9400_sup"
}
```
`slot_kind` 枚举：`lpu` | `mpu` | `sfu` | `subslot` | `nim_ehwic` | `pic` | `psu` | `fan` | `drive_bay` | `pcie` | `ocp_nic` | `blade` | `ctrl` | `nic_bay` | `cassette` | `ups_power_mod` | `ups_bypass` | `ups_ctrl` | `battery_shelf` | `battery_cell` | `odf_tray` | `door_front` | `door_rear_l` | `door_rear_r` | `roof_fan` | `pdu_0u` | `cable_duct` | `mccb_bay` | `hmi_bay` | `blank`。

#### (c) `PORT_ANCHOR_*` / `POWER_INLET_*` / `STACK_PORT_*`（连接锚点）

```json
{
  "component_type": "port_anchor",
  "slot": 1,
  "subslot": 0,
  "port_index": 24,
  "media": "sfp28",
  "connection_face": "front",
  "plug_insert_depth_m": 0.008
}
```
```json
{
  "component_type": "power_inlet_anchor",
  "psu_id": "PSU_1",
  "inlet_type": "c14",
  "feed_preference": "A",
  "connection_face": "rear"
}
```
`media` 枚举：`rj45` | `sfp` | `sfp_plus` | `sfp28` | `qsfp_plus` | `qsfp28` | `qsfp56` | `qsfpdd` | `qsfp112` | `osfp` | `lc_duplex` | `sc_simplex` | `sc_duplex` | `mpo12` | `mpo16` | `stack_dedicated` | `console_rj45` | `mgmt_rj45` | `usb`。

#### (d) `PORT_LED_*` / `STATUS_LED_*`（指示灯与单体模块告警）

```json
{
  "component_type": "status_led",
  "led_channel": "power",
  "module_id": "PSU_2",
  "connection_face": "rear"
}
```
> 每个可插拔 `PSU` / `FAN` / `DRIVE_BAY` FRU 自带绑定 `module_id` 的独立状态灯，对接 [RackDeviceItem.tsx](../../src/pages/RackManagement/Rack3D/RackDeviceItem.tsx#L148-L176) `hardwareSensors`，实现“2 号电源故障仅亮 2 号电源红灯”。

---

## 4. 建模工艺、离线解码器、LOD、双主题与全库体积预算

### 4.1 几何工艺标准（彻底消除旧版三大缺陷）

- **真实倒角与锐利法线**：统一使用 `Bevel Modifier`（`segments = 2`, 金属边 `0.5–1.5mm`, 柜体边 `2–4mm`）+ `Weighted Normal Modifier`（`keep_sharp=True`）+ `Sharp Edges`（折角 ≥ 35°），**禁止对 1 段倒角盒直接焊点平均法线**。
- **真实镂空与进深**：EIA-310 方孔、机柜门板蜂窝孔（LOD0 近景实体或高清 Alpha+Normal 烘焙）、SFP/QSFP/RJ45 端口内腔、服务器盘架散热槽、空调风口必须有真实凹陷与内部暗腔，**禁止用 `PlaneGeometry` 黑色贴片冒充孔洞/通风栅/螺丝槽**。
- **端口等宽无畸变**：同规格连接器笼必须从 `lib/connectors.blend` 实例化复制，严禁出现旧版 S6850 组间端口被压窄的 `pinched` 畸变。
- **真实丝印与数字**：端口编号、槽位号、厂商徽标、铭牌与告警警示一律使用清晰 UV 纹理贴图（`>= 1024px`），**废弃 `PlaneGeometry` 7 段折线数字**。
- **风扇组件**：真实曲面扇叶 + 轮毂 + 同心金属护网（可旋转时置于 `ROT_FAN_*`）。

### 4.2 PBR 贴图、双主题适应性与离线/可逆导出约束

- **UV 与通道规范**：全部静态网格具备干净 `TEXCOORD_0`；`BaseColor`（sRGB）+ `ORM`（Linear：`R=AO, G=Roughness, B=Metallic`）+ `Normal`（Linear, OpenGL `+Y`）。
- **双主题与核显 `eco` 亮度底线**：
  - 同一模型必须在 **机房亮色主题（白天）**、**机房/单柜深色主题**、**单柜关灯（`lights_out`）** 及 **核显 `eco` 模式（关闭实时阴影）** 四种环境下都清晰可读；
  - 禁止纯黑 Albedo（最低亮度 ≥ `#1B222C`）、禁止纯白 Albedo（最高亮度 ≤ `#DCE2E8`）；金属粗糙度 `roughness >= 0.24`（亮铬局部件除外），并通过烘焙 AO 在无实时阴影的 `eco` 模式下维持清晰立体结构感。
- **离线部署禁区（P0）**：
  - **默认禁止 Draco 压缩与任何需联网拉取 WASM 的扩展**（`@react-three/drei` `useGLTF` 默认会访问 `gstatic.com` CDN，私有化离线环境会直接报错）；
  - 默认输出 **标准未压缩 glTF 2.0 二进制 `.glb` + 内嵌优化 PNG/WebP 贴图**；
  - 若后续确需启用 Meshopt / Draco / KTX2，**必须先在 `public/decoders/` 离线打包对应 WASM 并在 `GLTFLoader` / `useGLTF.setDecoderPath` 显式指向本地路径**，且通过断网回归验证。
- **整机房/楼栋 `GLTFExporter` 可逆性（Round-trip）**：
  - 仅使用 glTF 2.0 Core 特性（及可安全降级的 `KHR_materials_emissive_strength`），避免非标准扩展导致 [roomSerialization.ts](../../src/pages/RackManagement/Rack3D/roomSerialization.ts) 的 `exportRoomToGlb()` 或 `BuildingDigitalTwinView` 导出时报错或丢贴图；
  - 外部用户自定义导入 `.glb` 推荐遵循同等最小契约（米制、`+Y up`、底面 `Y=0`、内嵌贴图、无 Draco CDN 依赖）。

### 4.3 多档 LOD 策略（对齐 `CameraController` / `gpuProfile` / 100 机柜场景）

| LOD 档位 | 使用场景 | 几何与材质要求 | 单件面数上限 |
| :--- | :--- | :--- | :--- |
| **`LOD0`** | 单柜 3D 视图（含微距观察、拉出维护、Slot 装配）与机房近景聚焦设备 | 全精度倒角、真实端口内腔、全量 Slot 锚点、独立 `PORT_LED`/`STATUS_LED`、独立 `HMI_SCREEN`/`HINGE`/`DRAWER` | 见 4.4 节详表 |
| **`LOD1`** | 机房 3D 中景（≤30 机柜常规巡检，[CameraController.tsx](../../src/pages/RackManagement/Rack3D/CameraController.tsx#L387) `medium` 档） | **整机合并为 1–2 个网格 / 1–2 个烘焙材质**，移除微距端口内腔、螺丝与独立端口 LED（用烘焙前脸贴图表现），保留正确外轮廓、门体与品牌辨识度 | 机柜/大件 ≤ 3,000 面；设备 ≤ 1,200 面 |
| **`LOD2`** | 百柜规模机房（>30–100+ 机柜 `low` 档）与楼栋数字孪生 `InstancedMesh`（[BuildingDigitalTwinView.tsx](../../src/pages/RackManagement/components/BuildingDigitalTwinView.tsx#L42)） | 极简单一网格（单材质、低分烘焙贴图或主色），无透明玻璃与复杂倒角，支持直接抽入 `InstancedMesh` 单 Draw Call 渲染 | ≤ 300 面 |

### 4.4 单件预算与全库总包体积红线（守护 Git 仓与 Docker 镜像）

| 资产级别（LOD0） | 典型对象 | 三角形上限 | PBR 贴图上限 | 静态材质合并数 | 单 GLB 体积目标 |
| :--- | :--- | :---: | :---: | :---: | :---: |
| **机柜本体（含门/顶盖）** | 7 款全量机柜 | ≤ 24,000 | 1024 | ≤ 6 | 300–800 KB |
| **1U 盒式网络/安全/配线** | 24P/48P/DC/AC/FW/Router | ≤ 15,000 | 1024 | ≤ 5（不含动态灯） | 200–500 KB |
| **框式空机框（4U–11U）** | C9407R/CE12800/S10500X/NE40E | ≤ 20,000 | 1024–2048 | ≤ 6 | 400–900 KB |
| **单个 FRU 模块** | 业务卡/主控/PSU/风扇/盲板 | ≤ 6,500 | 512 | ≤ 4 | 80–280 KB |
| **服务器 / 存储（1U–4U/8U）** | 宿主空箱（盘位用锚点） | ≤ 14,000 | 1024 | ≤ 5 | 250–600 KB |
| **单个硬盘托架 / ODF 托盘** | SFF/LFF/48F 盘 | ≤ 2,000 | 512 | ≤ 3 | 40–120 KB |
| **机房大件（单台宿主）** | CRAC/InRow/UPS/电池/PDF/ODF | ≤ 26,000 | 1024–2048 | ≤ 7 | 400–1,100 KB |
| **线缆接头/光模块/MEP 道具** | 34 项接头 & 消防机电件 | ≤ 2,500 | 256–512 | ≤ 3 | 30–150 KB |
| **楼栋外构件** | 屋顶冷机/雨棚/竖井 | ≤ 22,000 | 1024 | ≤ 6 | 400–900 KB |

- **全库总包体积红线**：全量独立厂商 + 全量 Slot/机柜/机房大件/LOD 预计总计 **180–260 个 `.glb`**，**`public/assets/3d/` 全库总大小上限严格控制在 ≤ 80 MB**（不含现有 `campus-trees/`）。实现手段：WebP 贴图压缩（离线浏览器原生支持）、合理控制贴图分辨率（512/1024 为主，仅旗舰正面/铭牌用 2048）、避免无意义高细分圆柱、共享底纹小尺寸平铺。
- **LED Draw Call 优化**：静态壳体严格按材质合并；动态 `PORT_LED_*` / `STATUS_LED_*` 在导出时共用按类别划分的基础暗态材质（≤ 2 个），仅由前端对已连接/告警端口按需克隆或后续切为 Uniform/Instanced 批量驱动，杜绝出厂堆砌 60+ 静态材质。

---

## 5. 标准件共享库与 34 项线缆/光模块目录（`cables_optics.json`）

### 5.1 硬件标准件库（`assets/source/blender/lib/`）

- **连接器母件**：RJ45 单口与 2×6 屏蔽联体笼（真实弹片槽+8 针镀金触点）、SFP/SFP+/SFP28 笼、QSFP+/QSFP28/QSFP56/QSFP-DD/QSFP112 笼、OSFP 800G 笼、LC Duplex / SC Duplex 耦合器（OS2 蓝 / OM3 水绿 / OM4 紫红 / APC 绿）、MPO12/MPO16 适配器、IEC C13/C14/C19/C20、国标五孔、Console/USB。
- **紧固件与工业件**：M6 方螺母螺钉、Torx T15、热插拔枢轴拉手、防尘毛刷条、EMI 蜂窝网、7/9 叶曲面轴流风机、重型脚轮与调平脚、嵌入式门锁与铰链、工业电容 HMI 框、指针压力表、急停按钮、MCCB/MCB 断路器、黄黑防撞护角、镀锡铜母排。

### 5.2 全量 34 项线缆与光模块 Prefab（对齐 [cables_optics.json](../../assets/catalog/cables_optics.json)）

全部线缆统一采用 **“高精度 Blender 接头/光模块 Prefab GLB（挂载于 `PORT_ANCHOR` / `POWER_INLET`）+ 运行时 Three.js Bezier 曲线线身”**：

| 类别 | 覆盖目录项（共 34 项） | Blender Prefab 要点 |
| :--- | :--- | :--- |
| **铜缆（2）** | Cat6 RJ45、Cat6A RJ45 | 透明水晶头 + 压线护套（Cat6A 屏蔽金属壳+略粗护套），颜色可配置 |
| **光纤跳线（6）** | LC-LC (OS2/OM3/OM4)、LC-SC、MPO12-MPO12、MPO16-MPO16 | LC 双工卡扣头、SC 方形头、MPO12/16 推拉宽头（按 OS2 黄/OM3 水绿/OM4 紫红着色） |
| **DAC / AOC（12）** | 10G SFP+、25G SFP28、40G QSFP+、100G QSFP28、200G QSFP56、400G QSFP-DD、400G QSFP112、800G OSFP | 带一体化压铸外壳、拉带（Pull Tab）与防弯折尾套（区别细线 AOC 与粗黑屏蔽线 DAC） |
| **分支线 Breakout（2）** | `100G QSFP28 → 4×25G SFP28`、`400G QSFP-DD → 4×100G QSFP28` | 主端 QSFP28/DD 头 + **分线器节点（Breakout Y-Boot Prefab）** + 4 路子端头 |
| **独立光模块（9）** | 1G SFP、10G SFP+、25G SFP28、40G QSFP+、100G QSFP28、200G QSFP56、400G QSFP-DD、400G QSFP112、800G OSFP | 金属散热鳍片（高速 400G/800G 特征）+ 彩色拉环（SR/LR 区分）+ 内嵌二级 `PORT_ANCHOR` 供光纤跳线二次插接 |
| **电源跳线（3）** | C13-C14、C19-C20、国标三插 → C13 | 模压弯头/直头插头，配合红（A 路）/蓝（B 路）/黑线身接入 `POWER_INLET_*_ANCHOR` |

---

## 6. 全量机柜与机柜附件规范（全量 7 种规格）

### 6.1 7 款全量机柜矩阵

| # | `asset_key` | 高度 | 宽×深（mm） | 原生结构特征（禁止拉伸） | 必填子锚点 / 活动件 |
| :-: | :--- | :---: | :---: | :--- | :--- |
| 1 | `rack_42u_600x1000` | 42U | 600 × 1000 | 标准网络/服务器柜，全穿孔 EIA-310 导轨 | `HINGE_DOOR_FRONT`、`HINGE_DOOR_REAR_L/R`、`ROOF_FAN`、`PDU_0U_A/B` |
| 2 | `rack_42u_600x1200` | 42U | 600 × 1200 | 加深后部 **+200mm**，双排 0U PDU 支架、后水平理线横梁 | 同上 + 深化后腔双 PDU 槽 |
| 3 | `rack_42u_800x1000` | 42U | 800 × 1000 | 两侧各 **+100mm 垂直理线通道**、实体梳线齿、上下穿线口 | 同上 + `CABLE_DUCT_L/R` |
| 4 | `rack_42u_800x1200` | 42U | 800 × 1200 | 宽深旗舰核心柜，双理线通道 + 深腔双路 PDU + 加强承重脚轮 | 全量锚点（网络核心主柜标杆） |
| 5 | `rack_47u_600x1200` | 47U | 600 × 1200 | **47U 加高**导轨（内高 `2.089m`），三段式侧板与加强顶框 | 全量锚点 + 47U 高 0U PDU |
| 6 | `rack_47u_800x1200` | 47U | 800 × 1200 | **47U 宽深高密旗舰**，双理线通道 + 深腔 + 三段侧板 | 全量锚点（高密算力标杆） |
| 7 | `rack_42u_open_frame`（`rack__42u`） | 42U | 600 × 800 | **开放式机架**：无侧板无前后门，重型底座与顶部横梁 | 仅 `PDU_0U` 与 `CABLE_DUCT_L/R` |

> 所有封闭柜的蜂窝网门拆为可动 `HINGE_*`（或独立门扇 FRU），**取代 [RackFrame.tsx](../../src/pages/RackManagement/Rack3D/RackFrame.tsx) 的平板贴图门**；导轨内置高清 UV 丝印 U 位号，并**废弃 [RackInfrastructureLayer.tsx](../../src/pages/RackManagement/Rack3D/RackInfrastructureLayer.tsx#L48-L50) 浮空重复的 M6 螺丝**。

### 6.2 机柜内配套附件（对应注册表全部 `draft` 附件）

- **盲板与托盘**：`1U/2U/4U` 快拆通风/实体盲板、`1U/2U` 固定承重托盘（含半宽双联托盘）、`1U` 滑轨抽拉托盘；
- **理线组件**：`1U` D 型环、手指型梳齿、毛刷面板、左右垂直理线槽；
- **机架配电与切换**：`1U` 8×C13 / 国标五孔横装 PDU、`0U` 16×C13 / 24×C13 / 32×C13+C19 竖装 PDU、智能计量 Metered/可控 Switched PDU（带 `HMI_SCREEN` 电流表）、`1U` ATS/STS、`1U` DC 配电；
- **运维与动环**：`1U` 抽拉式 LCD KVM（`DRAWER_TRAY` + `HINGE_LCD`）、`1U` KVM 切换器、温湿度传感器、漏水绳控制器、门磁、顶部风扇单元、接地铜排。

---

## 7. 网络设备独立厂商外观与全量 Slot 规范

### 7.1 7 大厂商交换机独立外观矩阵

| 厂商 | 工业美学特征 | 现存/补齐家族资产 | Slot / 物理方向 / 堆叠要求（建模前逐项核验官方手册） |
| :--- | :--- | :--- | :--- |
| **H3C（新华三）** | 浅银白拉丝铝前脸、红/炭灰饰条、圆角竖拉手、方形蜂窝进风 | `s5130s_ei`、`s5560x_ei`、`s6800`、`s6805`、`s6850`（**修复端口挤压**）、`s10500x_chassis_8u` | 盒式预留 `SUBSLOT_1` 扩展上联位 + IRF 光口堆叠标识；S10500X 拆空机框 + 板卡/主控/电源/风扇 |
| **Cisco（思科）** | 深炭灰/黑枪色阳极氧化面板、冰青点缀、切削铝拉手 | `c9300_24p`、`c9300_48p`、`n93180yc_fx3`、`c9407r_chassis_10u`（**补齐 SYS 与逐口 LED**） | C9300 含 `SUBSLOT_1`（`NM-8X`/`NM-2Q`）与 **背部 `STACK_PORT_1/2_ANCHOR`（StackWise）**；C9407R **10U 横插 7 槽（Slot 3–4 居中双主控）+ 底部 4×PSU** |
| **Huawei（华为）** | 银灰机身 + 深灰/黑铝前脸、华为红精致点缀、矩形蜂窝进风 | `s5755_h`、`s6730_h_v2`、`ce6800`、`ce12800_chassis_8u` | S5755/S6730 预留扩展子卡槽；CE12800 拆空机框 + **核验真实竖插/正交风道结构** + 全套 FRU |
| **Ruijie（锐捷）** | 蓝灰/深海蓝前脸、亮蓝指示条、斜槽进风风格 | `ruijie_campus_family`、`ruijie_s6510_dc_1u`、`ruijie_dc_family` | 区分园区盒式（带扩展槽）与 N18000/S69xx DC 核心框式空机框 + FRU |
| **ZTE（中兴）** | 钛灰机身、中兴青蓝饰条、规整工业矩阵孔 | 升级 `zxr10_9904_s`；**补齐** `zte_campus_family`（11U/5950 分拆）、`zte_zxr10_5960_family` | 框式空机框核验真实槽位方向与尺寸后建模 |
| **Maipu（迈普）** | 独立工业设计（补齐 `maipu_campus_family`、`maipu_dc_family`） | 由 `draft` 升级为完整 GLB（核验 NSS58xx/NSS18500 官方尺寸） | 区分盒式与核心框式（补齐 `height_u`） |
| **DPtech（迪普）** | 独立工业设计（补齐 `dptech_campus_family`、`dptech_dc_family`） | 由 `draft` 升级为完整 GLB（核验 LSW36xx/LSW66xx/DPX29000） | 区分园区/DC 盒式与核心框式 |
| **Generic（通用兜底）** | 中性深灰工业标准外观，无第三方徽标 | **按高度补齐**：`1U / 2U / 3U / 4U / 8U` 通用交换机（含 24P/48P/SFP/DC） | **根除多 U 设备借用 1U GLB 纵向拉伸 3 倍的 Bug** |

### 7.2 标准网络 FRU 模块库（`fru_catalog.json`）

- **主控卡（MPU / SUP）**：各厂商独立前脸（Console/MGMT/USB/主备灯/风道与真实拉手）；
- **业务线卡（LPU）**：`24/48×RJ45`、`24/48×SFP+/25G`、`24/36×100G QSFP28`（横向/竖向按宿主规范独立建模，自带逐口 `PORT_ANCHOR` 与 `PORT_LED`）；
- **盒式扩展上联子卡（`subslot 1`）**：`4×SFP+`、`8×SFP+`、`2×QSFP28`、`blank`；
- **电源与风扇**：AC/DC 热插拔电源模块（带 `POWER_INLET_*_ANCHOR` 与 `STATUS_LED_PWR_*`）、风扇框（带 `ROT_FAN_*` 与 `STATUS_LED_FAN_*`）、空槽盲板。

### 7.3 路由器（Router）独立厂商外观与 Slot 规范（对齐 `rack_asset_resolver.py` `router` 类型）

| 厂商 | 典型家族 | 形态与 Slot 架构 |
| :--- | :--- | :--- |
| **Cisco** | `ISR 4300/4400 (1U/2U)`、`ASR 1001-X/1002-HX (1U/2U)`、`ASR 9000` | `NIM_01..03_ANCHOR` / `SMX_01_ANCHOR` / `SPA_BAY_ANCHOR` + 固定 GE/SFP + 双 PSU |
| **Huawei** | `NetEngine AR6200/6300 (1U/2U/3U)`、`NE40E-X3/X8 (核心框式)` | `SIC/WSIC/XSIC_ANCHOR`（盒式插卡）或 `MPU + LPU + SFU + PSU + FAN`（核心框式） |
| **H3C** | `MSR3600/5600 (1U/2U)`、`CR16000 (核心框式)` | `HIM/MIM/SIC_ANCHOR` 扩展槽或核心框式全量 FRU |
| **Ruijie / Generic** | `RSR30/50/77`、`Generic Router 1U/2U/4U` | 通用扩展业务卡槽 + 双 PSU + `POWER_INLET_*` |

---

## 8. 非网络机柜设备独立厂商外观与全量 Slot 规范

### 8.1 服务器 / 存储 / 刀片（`compute/`）

- **独立厂商外观矩阵**：**Dell PowerEdge（R650/R750/R760）**、**HPE ProLiant（DL360/DL380）**、**Huawei FusionServer（1288H/2288H）**、**Inspur 浪潮（NF5280M6）**、**Lenovo ThinkSystem** + **Generic `1U / 2U / 4U GPU / 8U 刀片 / 2U 存储 / 4U 高密存储`**。
- **全量 Slot 结构**：
  - 前置盘位：`DRIVE_BAY_01..24_ANCHOR`（`2.5" SFF` / `3.5" LFF` / `E3.S NVMe`）→ FRU `drive_caddy_sff` / `drive_caddy_lff` / `drive_caddy_blank`，每盘自带 `STATUS_LED_DISK_<n>`；
  - 背部：`PSU_1..4_ANCHOR`（带 `POWER_INLET_*` 与 `STATUS_LED_PWR_*`）、`PCIE_RISER_1..N_ANCHOR`、`OCP_NIC_ANCHOR`；
  - 刀片机框（8U）：`BLADE_SLOT_01..08_ANCHOR`（计算刀片/盲板）+ 背部交换/管理/电源模块槽；
  - 存储阵列（2U/4U）：双/四控 `CTRL_A/B_ANCHOR` + 高密盘位或顶抽盘阵。

### 8.2 安全设备 / 无线 AC / 机架式电源 / 配线架

- **防火墙 / ADC / TAP / Console（`security/`）**：独立外观覆盖 **H3C SecPath F10xx**、**Huawei USG**、**DPtech FW**、**Generic 1U/2U**；含固定口 + **`NIC_SLOT_01..N_ANCHOR`**（可插拔 4×GE / 4×SFP+ / 2×QSFP+ 扩展卡/盲板）+ 双 PSU 槽；无线 AC 覆盖 **H3C WX35xx/55xx**、**Huawei AC6508/6805**、**Ruijie**、**Generic 1U**。
- **机架式 UPS 与电池包（`power_rack/`）**：独立外观覆盖 **APC/Schneider Smart-UPS SRT**、**Vertiv Liebert GXT5**、**Huawei UPS2000-G**、**Eaton 9PX**、**KEBOS 机架式**（涵盖 `1U/2U/3U` UPS 与 `2U/3U` 电池包）；全量 Slot：`BATT_MOD_01..N_ANCHOR`、`SNMP_CARD_ANCHOR`、`HMI_SCREEN_MAIN`、`POWER_INLET_*`。
- **配线架与机架式 ODF（`accessories/`）**：`Cat6/Cat6A 24/48 口`（逐口 `PORT_ANCHOR`，`front_rail` 对齐）、`LC 24/48 口`、`MPO/MTP 模块化配线箱`（`CASSETTE_01..04_ANCHOR` + 盲板）、`1U/2U` 抽拉式 ODF（`DRAWER_TRAY`）。

---

## 9. 机房级设施独立厂商外观与全量 Slot 规范（`room_facilities/`）

> **关键重构**：拆分目前混用的两组资产——`CRAC` 拆为 **靠墙式（`perimeter`）** 与 **列间式（`inrow`）**；`PDU` 拆为 **列头柜（`pdf`）** 与 **配电柜（`pdu`）**；用真正的 **模块化 ODF GLB** 替代纯程序化 [OdfCabinetUnit.tsx](../../src/pages/RackManagement/Rack3D/OdfCabinetUnit.tsx)。

### 9.1 独立厂商视觉矩阵

| 设施类别 | 独立厂商外观 | 真实物理结构与全量 Slot 锚点 |
| :--- | :--- | :--- |
| **塔式模块化 UPS**（`room_ups`） | **KEBOS（科博思）**、**Vertiv/Emerson (APM/EXM)**、**Schneider/APC (Galaxy/Symmetra)**、**Huawei (UPS5000-E/H)**、**Eaton (93PM)**、**Generic** | `HINGE_DOOR_FRONT` + **`PWR_MOD_01..N_ANCHOR`**（功率模块 vs 空槽盲板，准确呈现 120kVA/200kVA 与 N+1 冗余）+ `BYPASS_MOD_ANCHOR` + `CTRL_MOD_ANCHOR` + `HMI_SCREEN_MAIN` + `BADGE_PLATE_BRAND` + 顶进出线孔板 |
| **电池柜**（`room_battery`） | 与 **KEBOS / Vertiv / Schneider / Huawei / Eaton / Generic** 成套视觉语言 | `HINGE_DOOR_FRONT` + **`BATT_SHELF_01..04_ANCHOR`** + **`BATT_CELL_01..N_ANCHOR`**（在位电池块 vs 空位）+ 直流断路器面板 + 红黑/橙铜母排跨接线 |
| **靠墙精密空调**（`room_crac_perimeter`） | **Vertiv Liebert PEX**、**Huawei NetCol8000-A**、**Schneider Uniflair**、**Envicool 依米康**、**Generic** | 双开门 `HINGE_DOOR_L/R` + **`FAN_MOD_01..N_ANCHOR`**（含 `ROT_FAN_*`）+ 下/前送风百叶 + 滤网维护门 + `HMI_SCREEN_MAIN` + `BADGE_PLATE_BRAND` + `airflowDirection: "downflow"/"upflow"` |
| **列间空调**（`room_crac_inrow`） | **Vertiv Liebert CRV**、**Huawei NetCol5000-A/C**、**Schneider InRow**、**Envicool 列间**、**Generic** | 300/600mm 窄体深柜贴机柜排齐、前后通透穿孔风道 + **`FAN_MOD_01..N_ANCHOR`** + 前侧窄屏 `HMI_SCREEN_MAIN` + `airflowDirection: "front_to_back"` |
| **列头柜 PDF**（`room_pdf`） | **KEBOS**、**Schneider**、**Vertiv**、**Huawei**、**Generic** | 主开关 MCCB + 双路 A/B 分色区 + **`MCB_BANK_01..N_ANCHOR`** + `HMI_SCREEN_A/B` + 顶部母排插接箱 + `BADGE_PLATE_BRAND` |
| **机房配电柜 PDU**（`room_pdu`） | **Schneider**、**Vertiv**、**Huawei**、**Generic** | 配电/变压器重型柜体、急停旋钮、防雷/计量模块、`HINGE_DOOR_L/R`、`HMI_SCREEN_MAIN` |
| **ODF 光纤配线柜**（`room_odf`） | **Huawei**、**FiberHome 烽火**、**CommScope 康普**、**Generic** | 钢化玻璃前门 `HINGE_DOOR_FRONT` + **`ODF_TRAY_01..16_ANCHOR`**（`DRAWER_*` 可抽拉熔配盘，兼容 12F/24F/48F 与盲板，**对接后台 `odf.trays` 实时占纤/故障色**）+ 两侧大半径理纤环 |

### 9.2 走线桥架、冷通道、建筑、MEP 道具与楼栋外构件（标准化 PBR）

- **光纤槽道（黄）与强电桥架（镀锌 + A 红/B 蓝母排）**：`tray_straight_1m/2m`、`tray_elbow_90`、`tray_tee`、`tray_cross`、`tray_waterfall_drop`、`tray_endcap`（取代 [RoomFacilityGlbUnit.tsx](../../src/pages/RackManagement/Rack3D/RoomFacilityGlbUnit.tsx) 简陋黄色方盒）。
- **冷通道封闭模块**：推拉玻璃端门（`DRAWER_*`）、消防联动翻转天窗（`HINGE_*`）。
- **房间结构与运维件**：`room_column`、`room_door`（真透视防火门+闭门器+门禁+推杆锁）、`room_wall`、`room_fire`（FM-200 钢瓶柜）、`room_console`（双/三屏运维台 + `HMI_SCREEN_L/R`）、`room_hotspot`、`room_asset`。
- **机电 / 消防道具库（`mep/`，供 [DataCenterMepFireLayer.tsx](../../src/pages/RackManagement/Rack3D/DataCenterMepFireLayer.tsx) 实例化复用）**：`mep_fm200_bank`、`mep_nozzle_360`、`mep_detector_smoke_heat`、`mep_relief_damper`、`mep_exit_sign`、`mep_gas_warning_sign`、`mep_leak_panel`、`mep_meb_panel`、`mep_co2_extinguisher`。**挂墙件严格绑定墙体显隐，根除俯视悬空外露问题。**
- **楼栋外构件（`building/`）**：`building_rooftop_hvac`、`building_entrance_canopy`、`building_riser_shaft`。

---

## 10. 前后端运行时对接改造清单

1. **目录与 CI 校验演进（`assets/catalog/` & [validate_rackvision_catalog.py](../../backend/scripts/validate_rackvision_catalog.py)）**
   - `asset_registry.json` 扩展 `asset_version`、`mount_reference`、`floor_offset_y`、`width_class`、`airflow_direction`、`lod_paths`、`thumbnail_path`、`front_image_path`、`rear_image_path`、`slot_schema_version`、`accepted_fru_keys` 并补全缺失 `height_u`；
   - 新增 `fru_catalog.json`；将 `cables_optics.json` 34 项映射至接头/光模块 Prefab GLB；
   - 同步演进 `catalog_manifest.json` 与 `validate_rackvision_catalog.py`（兼容原有 120 条 SKU 校验同时纳入 v3 新增目录与 FRU/LOD 校验，不破坏既有测试 [test_catalog_import.py](../../backend/tests/rackvision/test_catalog_import.py)）。
2. **后端解析器（[rack_asset_resolver.py](../../backend/services/rack_asset_resolver.py)）**
   - **修复跨高度兜底 Bug**：`_height_matches` 覆盖最终 `global_generic` 回退分支，杜绝多 U 设备匹配 1U 模型；URL 自动附加 `?v=<asset_version>`；
   - 新增 `resolve_modular_assembly(device, physical_port_profile)`：消费 [rack_port_profile_service.py](../../backend/services/rack_port_profile_service.py) 的真实槽位/传感器数据，返回 `{ chassis_asset_key, slot_assignments, hmi_summary, fidelity }`，空槽显式填 `blank`。
3. **前端单柜 3D（`RackDeviceItem` / `RackAssetFrame` / `RackInfrastructureLayer` / `RackCableLayer` / `CameraController`）**
   - 支持按 `mount_reference` 对位（短深 `front_rail`/`rear_rail` 不按深度拉伸；支持前后共 U 与半宽并排）；取消对多 U 设备强制纵向拉伸；
   - 支持递归挂载 `SLOT_*_ANCHOR` 对应 FRU GLB 与单体模块故障灯（`PSU_1..N` / `FAN_1..N` / `DISK_1..N`）；
   - `RackCableLayer.tsx` 优先读取 `PORT_ANCHOR_*` 与 `STACK_PORT_*_ANCHOR` 世界坐标（配 34 项接头/光模块 Prefab），缺失时回退 [deviceSlotSpec.ts](../../src/pages/RackManagement/Rack3D/deviceSlotSpec.ts)；
   - `RackInfrastructureLayer.tsx` 电源线优先读取 `POWER_INLET_*_ANCHOR`（取代写死 `-1.77/+1.33`），移除浮空重复 M6 螺丝；`RackAirflowLayer` 读取 `airflowDirection`；
   - `CameraController` / `Rack3D/index.tsx` 优先读取 `focusZones` 微距点；移除 S6850 端口 55–56 硬编码遮挡块；
   - 启用 `PROXY_PICK` / `raycastSkip` 避免高密网格拖垮鼠标 Hover 性能。
4. **前端机房/楼栋 3D & 2D 面板联动**
   - `RoomFacilityGlbUnit` 拆分 `crac_perimeter`/`crac_inrow`、`pdf`/`pdu`，塔式 UPS 与 ODF 接入全量 Slot 装配与 `HMI_SCREEN_*` 动态贴图；
   - `DataCenterRoomScene` / `BuildingDigitalTwinView` 按 `resolveRackLodTier` 与 `gpuProfile` 加载 `LOD0/LOD1/LOD2`；
   - 修复俯视墙体隐藏时挂墙 MEP 悬空、机房标签重叠、单柜折叠侧栏 Canvas 黑边；
   - 2D 机柜图（`RackElevation.tsx`）与资产选择器直接复用 Blender 同源自动渲染的 `front.webp` / `rear.webp` / `thumb.webp`。

---

## 11. 2D/缩略图同源出图、自动化质检与验收门禁

### 11.1 Blender 同源自动出图（一源三用）

每次导出 LOD0 `.glb` 时，脚本自动以正交相机与标准工作室三点布光输出 3 张轻量 WebP（写入 `public/assets/3d/thumbnails/`）：
- `<asset_key>_front.webp`（透明背景正交正视图，供 2D 机柜前面板使用）；
- `<asset_key>_rear.webp`（透明背景正交背视图，供 2D 机柜后面板使用）；
- `<asset_key>_thumb.webp`（`512×512` 45° 缩略图，回填 `asset_registry.json` `thumbnail_path`）。

### 11.2 三道自动化门禁

1. **Blender 源工程门禁（`scripts/blender/validate_blend.py`）**：
   - 公制米制单位、零未应用缩放/旋转、零翻面法线、零孤儿数据块；
   - 存在唯一 `NEXORA_ASSET_ROOT`，无重名节点（尤其是 `PORT_LED_*`、`STATUS_LED_*`、`SLOT_*_ANCHOR`、`POWER_INLET_*`）；
   - 全部静态网格存在合法 `TEXCOORD_0` 与 PBR 节点；执行中**严禁调用 `read_factory_settings()`**。
2. **GLB 产物与离线兼容门禁（`scripts/validate-rackvision-v3-glbs.mjs` + `validate_rackvision_catalog.py`）**：
   - 零 `NaN/Inf`、包围盒误差 ≤ `1mm`、原点符合 `mountReference`、必选 `extras` 完整；
   - **离线解码器检查**：若包含 Draco/Meshopt/KTX2 扩展，校验 `public/decoders/` 本地 WASM 存在，否则直接拦截报错；
   - **`GLTFExporter` Round-trip 检查**：确保整机房/楼栋导出兼容；
   - **预算与总包红线检查**：单件面数/材质/体积符合 §4.4，且 `public/assets/3d/` 全库总大小 ≤ `80 MB`；
   - 校验 `assets/build/glb/` 与 `public/assets/3d/` 字节一致，且 `validate_rackvision_catalog.py` 通过。
3. **双环境实景视觉验收**：
   - Blender EEVEE 多角度渲染图（正/背/45°/微距/开门抽屉/FRU 装配态）+ 亮色与深色双背景可读性确认；
   - Nexora 实机浏览器截图对照：`/dcim/racks`（单柜 3D `daylight`/`lights_out`、2D 正反面板）与 `/dcim/rooms`（亮/暗主题、全景/俯视/剖切、核显 `eco` 模式）。

---

## 12. 分阶段实施路线图

| 阶段 | 核心交付物 | 退出标准 |
| :--- | :--- | :--- |
| **Phase 0：基建、标准库与门禁** | `scripts/blender/` 建模/烘焙/LOD/2D出图/导出/校验管线 + `lib/*.blend`（连接器、紧固件、风机、HMI、PBR 材质库 + 首批 P0 线缆/光模块 Prefab）+ `validate-rackvision-v3-glbs.mjs` + `fru_catalog.json` 骨架 + `validate_rackvision_catalog.py` 演进 | 标准件微距与门禁脚本全绿，零外网解码器依赖 |
| **Phase 1：端到端标杆打样** | `rack_42u_600x1000`（LOD0–2）+ `cisco_c9300_24p`（带 `NM` 槽 + StackWise 口）+ `h3c_s6850`（修复端口挤压）+ `cisco_c9407r_10u` 空框与横插 FRU + 配套 `RackDeviceItem` / `RackCableLayer` / `RackInfrastructureLayer` / Resolver 改造 | 线上 `J-01` 实景无拉伸、无浮空螺丝、电源线/跳线精准入孔、LED 与 2D 图同步验收通过 |
| **Phase 2：全量 7 款机柜与机柜附件** | 其余 6 款机柜（含 800 宽、1200 深、47U、开放架，全含 LOD0–2）+ 盲板/理线/托盘/KVM/机架 PDU/ATS/传感器 | 全量机柜与附件尺寸、铰链门、0U PDU、双面共 U 与半宽并排验证通过 |
| **Phase 3：全量网络厂商（交换机 + 路由器）与 34 项线缆/光模块** | Cisco / Huawei / H3C / Ruijie / ZTE / Maipu / DPtech 独立交换机与路由器家族 + Generic `1U/2U/3U/4U/8U` + 全量主控/线卡/NIM/子卡/PSU/风扇/盲板 + 全部 34 项 Prefab | 跨厂商高辨识度、零跨高度拉伸、断点与分支线渲染通过 |
| **Phase 4：机房设施独立厂商与全量 Slot** | KEBOS/Vertiv/Schneider/Huawei/Eaton 塔式 UPS & 电池柜、靠墙与列间 CRAC、PDF vs PDU、ODF 托盘模块化、模块化桥架、冷通道、MEP 道具库、楼栋 3 件套（均含 LOD） | `/dcim/rooms` 亮/暗双主题、全景/俯视/百柜 `eco` 流畅验收，零挂墙悬空与标签重叠 |
| **Phase 5：服务器/存储/安全/机架 UPS 与收尾** | Dell/HPE/Huawei/Inspur/Lenovo/Generic 服务器与存储全量盘位/PSU/PCIe/刀片 + 防火墙/AC/机架 UPS 抽屉 + 旧 `modular_demo` 清理 + 全库体积红线复检 | 全库 `.glb ≤ 80 MB`、v3 门禁与实机回归全绿 |

---

## 13. 实施前待核验清单（遵循“不猜测”原则）

- [ ] **框式交换机/路由器官方手册核验**：确认 `H3C S10500X/CR16000`、`Huawei CE12800/NE40E`、`Ruijie RG-N18000`、`ZTE ZXR10 9904-S/C89E`、`Maipu NSS18500` 的真实槽位方向（横插 vs 竖插）、外形尺寸、风道方向与主控/电源/风扇框位置；
- [ ] **机房厂商实际型号参考确认**：确认 `KEBOS`（120kVA UPS / 480V 电池柜 / 列头柜）、`Vertiv`、`Schneider`、`Huawei NetCol/UPS5000`、`Envicool`、`FiberHome/CommScope ODF` 的目标采购型号与外观参考；
- [ ] **服务器/存储与路由器首批厂商优先级**：确认除 Generic 外首批优先建模的服务器（如 Dell R750/R760、HPE DL380、Huawei 2288H、浪潮 NF5280M6）与路由器家族；
- [ ] **`.blend` 源工程归档位置确认**：明确 `.blend` 源工程存放目录/Git LFS 方案，确保仓库主分支仅保留轻量化 `.glb` 与自动渲染缩略图。

---

## 14. Phase 0 + Phase 1 完成状态与换机接续指南（2026-12-25）

### 14.1 已完成并验收的交付物

| 层级 | 状态 | 关键产物 / 校验结果 |
| :--- | :---: | :--- |
| **Blender 5.3.1 脚本管线** | ✅ | `scripts/blender/{generate_textures,common,build_lib,build_rack,build_switches,build_c9407r,build_all_phase1,render_previews,convert_thumbs_webp,validate_blend}.py`（**注意**：本机双显卡环境下无头 EEVEE 易卡死，预览与缩略图采用 Cycles CPU 渲染） |
| **Phase 1 标杆宿主（含 LOD1/2 + WebP 缩略图）** | ✅ | `rack_42u_600x1000.glb`（`asset_version: 0bd8cf14`，18,448 面 / 1,318 KiB）、`cisco_catalyst_9300_24p.glb`（`355c0e6d`，8,284 面 / 614 KiB）、`h3c_s6850_family.glb`（`1ffd0e6a`，11,602 面 / 871 KiB，已根除端口挤压与背面波纹）、`cisco_catalyst_9407r_chassis_10u.glb`（`5309a74e`，10,806 面 / 739 KiB，空机框 + 唯一 `STATUS_LED_SYS`） |
| **Phase 1 可插拔 FRU 模块（8 件）** | ✅ | `fru_cisco_nm8x`（`08041697`）、`fru_cisco_nm_blank`（`d48b6111`）、`fru_cisco_c9400_sup`（`d243eecf`）、`fru_cisco_c9400_lc48ux`（`c967157c`）、`fru_cisco_c9400_lc48s`（`3fe068db`）、`fru_cisco_c9400_lc36cq`（`a8e463c9`）、`fru_cisco_c9400_blank`（`3071fed9`）、`fru_cisco_c9400_psu`（`1948c17a`） |
| **目录、同步与门禁** | ✅ | `assets/catalog/fru_catalog.json`（49 项）、`assets/catalog/asset_registry.json`（4 宿主已同步 `approved`）、`scripts/validate-rackvision-v3-glbs.mjs`（20/20 PASS，字节一致，全库 **17.44 / 80 MB**，零 Draco/KTX2/`KHR_texture_transform`）、`scripts/sync-rackvision-v3-manifest.mjs --check`（exit 0）、`backend/scripts/validate_rackvision_catalog.py`（`valid: true`） |
| **后端解析器** | ✅ | `backend/services/rack_asset_resolver.py`（修复跨高度兜底拉伸、`?v=<asset_version>` 缓存参数、`resolve_modular_assembly()`、`(path, st_mtime_ns, st_size)` 自动失效缓存）；pytest `test_rack_asset_resolver_v3.py` + `test_placement_api.py` + `test_catalog_import.py` **17/17 PASS** |
| **前端单柜 3D 运行时** | ✅ | `RackDeviceItem.tsx` / `RackAssetFrame.tsx` / `RackInfrastructureLayer.tsx` / `RackCableLayer.tsx` / `RackScene.tsx` / `index.tsx`（`>0.5U` 防拉伸、`mountReference` 对位、`SLOT_*_ANCHOR` FRU 装配、原生铰链门、去除浮空重复 M6 螺丝、`PORT_ANCHOR`/`POWER_INLET`/`focusZones` 对接、修复 `pr-72` 与 R3F 内联宽锁导致的右侧 `~268px` Canvas 黑边及 `综合网络柜` 徽章挤压）；`tsc --noEmit` 0 错误、Rack3D Vitest **12/12 文件 87/87 PASS** |
| **实机浏览器验收（`J-01`）** | ✅ | 45° 全柜、蜂窝门开合、C9300+`NM-8X` 正反微距与红蓝电源线插孔、3U `112121` 防拉伸回退、侧栏/浮层切换零黑边（`1138.4 -> 1406.4px`）、`cisco_catalyst_9300_24p.glb?v=355c0e6d` 实时生效，零 Console/WebGL/HTTP 报错 |

### 14.2 已知非阻塞项（留待 Phase 2 顺手清理）

- `rack_42u_600x1000.glb` 内侧导轨横支架块略厚重（Phase 2 建其余 6 款机柜时统一修薄为 L 型钣金件）；
- `rack_42u_600x1000.glb`（硬编码路径）与 `fru_cisco_nm8x.glb`（`default_fru_key` 回退路径）尚未附带 `?v=<hash>`；
- `rack_42u`（1,318 KB）、`c9300`（614 KB）、`s6850`（871 KB）与 3 张线卡略高于 §4.4 软目标（均远低于 2× 硬上限），后续可按需压低 WebP 贴图质量瘦身；
- 既有无关测试失败：`backend/tests/rackvision/test_layout_contract.py:94`（`KeyError: 'front_color'`）需单独排查。

### 14.3 换开发机接续测试与构建步骤

1. **拉取代码后直接验证**（无需先装 Blender 即可跑全套校验与实机预览）：
   ```powershell
   node scripts/validate-rackvision-v3-glbs.mjs --assets rack_42u_600x1000 cisco_catalyst_9300_24p h3c_s6850_family cisco_catalyst_9407r_chassis_10u "fru_*"
   node scripts/sync-rackvision-v3-manifest.mjs --check
   .venv/Scripts/python.exe backend/scripts/validate_rackvision_catalog.py
   npm run lint
   npx vitest run --config vitest.config.ts src/pages/RackManagement/Rack3D/
   PYTHONPATH=backend .venv/Scripts/python.exe -m pytest backend/tests/rackvision/test_rack_asset_resolver_v3.py backend/tests/rackvision/test_placement_api.py backend/tests/rackvision/test_catalog_import.py
   ```
   > 说明：`assets/build/glb/` 被 `.gitignore`（`build/`）忽略，新开发机运行前可从 `public/assets/3d/` 复制镜像或由 Blender 脚本重新导出；本地 `.blend` 源工程（`assets/source/blender/**`）与临时贴图（`assets/source/textures/v3/**`）按 §3.1 未提交至 Git 仓库，可在新开发机运行 `scripts/blender/build_all_phase1.py` 一键重建。
2. **下一阶段入口**：Phase 3 — 全量网络厂商（交换机 + 路由器）与 34 项线缆/光模块 Prefab。

---

## 15. Phase 2 完成状态（全量 7 款机柜与机柜附件，2026-12-25）

| 层级 | 状态 | 关键产物 / 校验结果 |
| :--- | :---: | :--- |
| **全量 7 款机柜 GLB（LOD0–2 + 缩略图）** | ✅ | `scripts/blender/{build_rack,build_racks_phase2}.py` 生成全部 7 款原生规格机柜：`rack_42u_600x1000`（`bcc5f2d3`，已修薄 L 型内导轨支架）、`rack_42u_600x1200`（`e7aaf3bf`）、`rack_42u_800x1000`（`dd63a88e`）、`rack_42u_800x1200`（`bae7bdf9`）、`rack_47u_600x1200`（`c61d4d32`）、`rack_47u_800x1200`（`c65d4fff`）、`rack_42u_open_frame`（`b2ca0d77`，无门无侧板，`railFaceZ=0.360`） |
| **机柜配电与切换附件（11 件，LOD0–2 + 缩略图）** | ✅ | `scripts/blender/build_rack_power.py` 覆盖 1U/0U/智能计量/可控 PDU、ATS/STS 与 1U DC 配电（`rack__1u_8_c13_pdu`、`rack__1u_6_8_pdu`、`generic_pdu_0u`、`rack__0u_16_c13_pdu`、`rack__0u_24_c13_pdu`、`rack__0u_32_c13_c19_pdu`、`rack__pdu_metered`、`rack__pdu_switched`、`rack__ats`、`rack__sts`、`rack__1u_dc_power_distribution_unit`） |
| **机柜结构/理线/运维/动环附件（20 件，LOD0–2 + 缩略图）** | ✅ | `scripts/blender/build_rack_accessories.py` 覆盖盲板（1U/2U/4U）、固定/半宽/抽拉托盘、D 型环/梳齿/毛刷/左右垂直理线槽、1U LCD KVM（`DRAWER_TRAY` + `HINGE_LCD`）、IP KVM、温湿度/漏水/门磁传感器、顶部 4 风扇单元（`ROT_FAN_01..04`）与后装接地铜排（`rear_rail`） |
| **目录同步与门禁** | ✅ | 6 款新增规范机柜与 31 款附件全部登记为 `approved`，`sync-rackvision-v3-manifest.mjs --check`、`validate-rackvision-v3-glbs.mjs`（严格校验 + 字节一致性）、`validate_rackvision_catalog.py`（106 条资产 + 49 条 FRU）全绿 |
| **前后端运行时与 §14.2 清理** | ✅ | `RackAssetFrame.tsx` 切换为 7 款规格解析并全量附带 `?v=<hash>`、`RackDeviceItem.tsx` 补齐 `default_fru_key` 缓存哈希（含 `fru_cisco_nm8x?v=08041697`）与按柜 `railFaceZ` 对位、双面共 U 与半宽并排（`±0.110m`）；`RackInfrastructureLayer.tsx` 对接 `PDU_0U_*` 锚点并适配开放式机架；`rack_asset_resolver.py` 新增 `resolve_rack_asset()` 与 Phase 2 全品类附件解析 |
| **既有无关失败排查记录** | ℹ️ | `backend/tests/rackvision/test_layout_contract.py:94`（`KeyError: 'front_color'`）根因为提交 `9054e65c` 移除 `get_rack_layouts_batch()` 中不存在的 `dt.front_color` 列后遗留的旧断言，按范围边界留待独立修复 |

---

## 16. Phase 3 完成状态（全量网络厂商交换机/路由器与 34 项线缆/光模块，2026-12-25）

| 层级 | 状态 | 关键产物 / 校验结果 |
| :--- | :---: | :--- |
| **34 项线缆与光模块 Prefab（LOD0 + 缩略图）** | ✅ | `scripts/blender/build_cables_optics.py` 产出铜缆（2）、光纤跳线（6）、DAC/AOC（12）、一分四分支线（2）、独立光模块（9，均内嵌 `PORT_ANCHOR_FRONT_OPTIC_1` 供二次插接）、电源线（3）；全部 `mount_reference="anchor_origin"`、260–868 面、21.0–65.9 KiB，与 `cables_optics.json` 34/34 一一映射 |
| **6 款遗留厂商交换机 + 4 款 Generic 多 U 交换机（LOD0–2 + 缩略图）** | ✅ | `scripts/blender/build_switches_phase3.py` 完成 `zte_campus_family`（11U）、`zte_zxr10_5960_family`（1U）、`maipu_campus_family`（1U）、`maipu_dc_family`（2U）、`dptech_campus_family`（1U）、`dptech_dc_family`（1U）独立工业外观（`dimension_status="pending_verification"`），以及 `generic_switch_2u/3u/4u/8u`（`generic_standard`）根除多 U 拉伸 |
| **10 款路由器家族（LOD0–2 + 缩略图）** | ✅ | `scripts/blender/build_routers_phase3.py` 完成 `cisco_isr_4300_1u`、`cisco_asr_1001x_1u`、`huawei_ar6200_1u`、`huawei_ne40e_chassis_8u`、`h3c_msr3600_1u`、`h3c_cr16000_chassis_8u`、`ruijie_rsr30_1u`（均 `pending_verification`）及 `generic_router_1u/2u/4u`（`generic_standard`） |
| **目录同步与解析器支持** | ✅ | `asset_registry.json` 增至 **154** 条（全部 54 项 Phase 3 资产经 `sync-rackvision-v3-manifest.mjs --approve --from-glb` 同步为 `approved`），`cables_optics.json` 增补 `asset_key`/`prefab_glb`/`thumbnail_path`；`rack_asset_resolver.py` 补齐 ZTE/Maipu/DPtech 厂商别名、路由器中文别名、非 generic 框式路由器 `>=4U` 弹性匹配与家族打分规则（并修复 `generic_switch_8u` 误匹配 6U 未知路由器问题） |
| **CI 锁文件修复** | ✅ | 修复提交 `3abaf521` 在 npm 11 下误删 9 个 `mongoose/mongodb -> gcp-metadata@7.0.1` 可选对等依赖导致的 Docker (`npm 10`) `EUSAGE` 失败（提交 `0f4fed54`） |

---

## 17. Phase 4 完成状态（机房级设施、走线桥架、冷通道、MEP 与楼栋外构件，2026-12-25）

| 层级 | 状态 | 关键产物 / 校验结果 |
| :--- | :---: | :--- |
| **供配电设施（21 件，LOD0–2 + 缩略图）** | ✅ | `scripts/blender/build_room_power.py` 产出 `room_ups_{kebos,vertiv,schneider,huawei,eaton,generic}`、`room_battery_{kebos,vertiv,schneider,huawei,eaton,generic}`、`room_pdf_{kebos,schneider,vertiv,huawei,generic}`、`room_pdu_{schneider,vertiv,huawei,generic}`（全部 `mount_reference="floor"`，厂商 `dimension_status="pending_verification"`，generic `"generic_standard"`） |
| **精密空调与模块化 ODF（14 件，LOD0–2 + 缩略图）** | ✅ | `scripts/blender/build_room_cooling_odf.py` 产出 `room_crac_perimeter_{vertiv,huawei,schneider,envicool,generic}`（`downflow`）、`room_crac_inrow_{vertiv,huawei,schneider,envicool,generic}`（`front_to_back`，300mm 窄体）、`room_odf_{huawei,fiberhome,commscope,generic}`（钢化玻璃门 + `ODF_TRAY_01..12_ANCHOR`） |
| **桥架、冷通道、房间结构、MEP 与楼栋外构件（25 件，LOD0/1/2 + 缩略图）** | ✅ | `scripts/blender/build_room_infra_mep.py` 产出 `tray_*`（7）、`cold_aisle_*`（2）、`room_{column,door,fire,console}`（4）、`mep_*`（9，含 5 件 `mount_reference="wall"` 挂墙件）、`building_*`（3） |
| **前端运行时接线** | ✅ | `RoomFacilityGlbUnit.tsx` 拆分 `crac_perimeter`/`crac_inrow` 与 `pdf`/`pdu` 并新增厂商感知与 `?v=<hash>` 解析；`OdfCabinetUnit.tsx` 保留程序化兜底并导出 `resolveOdfAssetKey`/`resolveOdfGlbUrl`；`DataCenterMepFireLayer.tsx` 与 `DataCenterRoomScene.tsx` 将 5 类挂墙 MEP 件严格绑定墙体与俯视/剖切显隐；新增 `roomFacilitiesV3.test.ts`（11 用例） |
| **目录同步与体积预算** | ✅ | 60 项 Phase 4 资产全部登记为 `approved` 并同步 `asset_registry.json`（总计 **214** 条）与 `catalog_manifest.json`（`v3_approved_host_assets=121`、`v3_approved_prefab_assets=34`、`v3_approved_fru_assets=8`）；`fru_catalog.json` 补齐 6 项 `draft` 锚点引用 FRU；全库体积 **59.43 MB / 80 MB**（413 GLB），为 Phase 5 预留约 **20.57 MB** 空间 |

---

## 18. Phase 5 完成状态与 v3.1 全阶段闭环（2026-12-25）

| 层级 | 状态 | 关键产物 / 校验结果 |
| :--- | :---: | :--- |
| **服务器 / 存储 / 刀片与计算 FRU（16 件）** | ✅ | `scripts/blender/build_compute_phase5.py` 产出 5 款独立厂商 2U 服务器（`dell_poweredge_r750_2u`、`hpe_proliant_dl380_2u`、`huawei_fusionserver_2288h_2u`、`inspur_nf5280m6_2u`、`lenovo_thinksystem_sr650_2u`，`pending_verification`）、6 款 Generic 1U/2U/4U GPU/8U 刀片/2U & 4U 存储（`rack__1u__6`、`rack__2u__3`、`rack__4u_gpu`、`rack__8u`、`rack__2u__4`、`rack__4u__2`，`generic_standard`）及 5 款计算 FRU（`fru_drive_caddy_sff`、`fru_drive_caddy_lff`、`fru_drive_caddy_blank`、`fru_blade_compute`、`fru_server_psu`，`anchor_origin`） |
| **安全设备 / 无线 AC / OOB / 短深配线架与机架 ODF（21 件）** | ✅ | `scripts/blender/build_security_patch_phase5.py` 产出 6 款独立厂商防火墙与无线 AC（`h3c_secpath_f1000_1u`、`huawei_usg6000_1u`、`dptech_fw1000_1u`、`h3c_wx3500_ac_1u`、`huawei_ac6805_1u`、`ruijie_ac_1u`，`pending_verification`）、6 款 Generic 安全/ADC/TAP/带外设备（`generic_firewall_2u`、`rack__1u__7`、`rack__2u__5`、`rack__1u_adc`、`rack__1u_tap_npb`、`rack__1u_console_server`）及 9 款短深配线架/抽拉 ODF（`generic_patch_panel_1u`、`rack__cat6_24_rj45`、`rack__cat6a_24`、`rack__cat6_48`、`rack__lc_24`、`rack__lc_48`、`rack__mpo_mtp`、`rack__1u_odf`、`rack__2u_odf`，全部 `front_rail`、配线架深度 `<= 0.15m` / ODF `<= 0.30m`） |
| **机架式 UPS / 电池包与电源 FRU（12 件）** | ✅ | `scripts/blender/build_rack_ups_phase5.py` 产出 5 款独立厂商 2U 机架 UPS（`apc_smartups_srt_2u`、`vertiv_gxt5_2u`、`huawei_ups2000g_2u`、`eaton_9px_2u`、`kebos_rack_ups_2u`，`pending_verification`）、5 款 Generic 1U–3U UPS 与 2U/3U EBM 电池包（`rack__1u_ups`、`rack__2u_ups`、`rack__3u_ups`、`rack__2u_ups_battery_pack`、`rack__3u_ups_battery_pack`）及 2 款电源 FRU（`fru_ups_batt_drawer`、`fru_ups_snmp_card`，`anchor_origin`） |
| **旧版 `modular_demo` 清理与解析器扩展** | ✅ | 删除 `public/assets/3d/modular_demo/`（8 个旧版 `+Z up` 演示 GLB，释放 **2.08 MB**）与废弃脚本 `scripts/rackvision/modular.mjs`（同步移出 `scripts/build-rackvision-v2-glbs.mjs`）；`backend/services/rack_asset_resolver.py` 补齐 Phase 5 全厂商中英文别名、计算/安全/AC/配线/机架 UPS 类别归一化与候选打分，严格保留 `_height_matches` 防拉伸守卫；`test_rack_asset_resolver_v3.py` 扩展至 **17** 项全绿 |
| **目录同步、遗留别名说明与总包体积复检** | ✅ | 42 项 Phase 5 宿主资产全部登记为 `approved`（`asset_registry.json` 总计 **230** 条，`catalog_manifest.json` 同步 `v3_approved_host_assets=163`、`v3_approved_fru_assets=15`、`v3_approved_prefab_assets=34`），7 项 Phase 5 FRU 同步至 `fru_catalog.json`（总计 **62** 条）；目录中仅余 7 条旧版工作簿机柜别名（`rack__42u_600_1000`、`rack__42u_600_1200`、`rack__42u_800_1000`、`rack__42u_800_1200`、`rack__47u_600_1200`、`rack__47u_800_1200`、`rack__42u`）保持 `draft` 作为向后兼容键（已由 `resolve_rack_asset()` 映射至 Phase 2 批准的 7 款规范 `rack_*` GLB）。全库最终体积 **65.09 MB / 80 MB**（538 个 `.glb`，GLB 本体 58.65 MB + WebP 缩略图 6.44 MB），充裕低于 80 MB 红线 |


