# 第三方许可证审计

审计日期：2026-07-17。目标平台：Windows 11 x64、CPython 3.13。结论只覆盖下列固定版本和实际 PyPI wheel；升级版本、换平台或改为源码构建必须重新审计。许可证判断不是法律意见。

## 1. 审计方法

1. 查询官方 PyPI JSON 的当前版本、`Requires-Dist` 和发布文件；
2. 下载目标平台实际 wheel 到系统临时目录，不写入 `third_party/`；
3. 检查 wheel 的 `METADATA`、LICENSE/NOTICE、捆绑二进制和必需传递依赖；
4. 对照官方仓库 LICENSE/README；GitHub API 在本机未登录且匿名 API 返回403，因此 commit 映射未作为放行依据；
5. 只有许可证位于需求白名单且分发义务可执行的组件进入 `requirements.lock`。

官方来源：[Panda3D](https://github.com/panda3d/panda3d)、[pyzmq](https://github.com/zeromq/pyzmq)、[libzmq](https://github.com/zeromq/libzmq)、[Lark](https://github.com/lark-parser/lark)、[fastjsonschema](https://github.com/horejsek/python-fastjsonschema)、[Ruckig](https://github.com/pantor/ruckig)、[Pinocchio](https://github.com/stack-of-tasks/pinocchio)、[Bullet](https://github.com/bulletphysics/bullet3)、[pyglet](https://github.com/pyglet/pyglet)。发布文件来自各项目的 `https://pypi.org/pypi/<name>/json`。

## 2. 放行组件

### pyzmq 27.1.0

| 字段 | 结果 |
|---|---|
| 地址/固定版本 | https://pypi.org/project/pyzmq/ / 27.1.0 |
| wheel | `pyzmq-27.1.0-cp312-abi3-win_amd64.whl` |
| SHA-256 | `9ce490cf1d2ca2ad84733aa1d69ce6855372cb5ce9223802450c9b2a7cba0ccf` |
| 主许可证 | BSD-3-Clause |
| 使用方式 | Python 导入；wheel 内二进制链接/捆绑 libzmq |
| 修改源代码 | 否 |
| 动态链接 | Python 扩展动态装载；wheel 自带 ZeroMQ 实现 |
| NOTICE | wheel 无单独 NOTICE；再分发需保留 wheel 携带的许可证 |
| 必需传递依赖 | CPython 无外部 `Requires-Dist`；wheel 携带 libzmq MPL-2.0、libsodium ISC、Tornado 许可证 Apache-2.0 |
| 风险结论 | **放行，有条件**。MPL-2.0 只覆盖其文件，不要求本项目整体开源；分发时提供对应源码获取方式并保留许可证。不得修改/静态合并 MPL 源文件而不重新审计。 |

### Lark 1.3.1

| 字段 | 结果 |
|---|---|
| 地址/固定版本 | https://pypi.org/project/lark/ / 1.3.1 |
| wheel / SHA-256 | `lark-1.3.1-py3-none-any.whl` / `c629b661023a014c37da873b4ff58a817398d12635d3bbb2c5a03be7fe5d1e12` |
| 许可证 | MIT |
| 使用方式 | 有限 ST/SCL parser；纯 Python |
| 修改/动态链接 | 不修改；不适用 |
| NOTICE | 无；保留 LICENSE |
| 必需传递依赖 | 无。regex/js2py/interegular 等均为未启用 extra |
| 风险结论 | **放行，低风险**。 |

### fastjsonschema 2.21.2

| 字段 | 结果 |
|---|---|
| 地址/固定版本 | https://pypi.org/project/fastjsonschema/ / 2.21.2 |
| wheel / SHA-256 | `fastjsonschema-2.21.2-py3-none-any.whl` / `1c797122d0a86c5cace2e54bf4e819c36223b552017172f32c5c024a6b77e463` |
| 许可证 | BSD-3-Clause（wheel LICENSE 已检查） |
| 使用方式 | 启动时编译本地 JSON Schema；纯 Python |
| 修改/动态链接 | 不修改；不适用 |
| NOTICE | 无；保留 LICENSE |
| 必需传递依赖 | 无；METADATA 中依赖均只属于 `devel` extra |
| 风险结论 | **放行，低风险**。相比 `jsonschema` 4.26.0 避免 attrs/referencing/rpds 等运行时链。 |

### Ruckig 0.19.4

| 字段 | 结果 |
|---|---|
| 地址/固定版本 | https://pypi.org/project/ruckig/ / 0.19.4 |
| wheel / SHA-256 | `ruckig-0.19.4-cp313-cp313-win_amd64.whl` / `b5a3cbe5bced4b0993e93737000c49c574786cebca314d1bed725cd44114645c` |
| 主许可证 | MIT |
| 使用方式 | Python 扩展；每两个相邻路点做本地点到点时间参数化 |
| 修改/动态链接 | 不修改；Python 动态装载扩展 |
| NOTICE | 无；保留主 LICENSE 及 wheel 中第三方 LICENSE |
| 必需传递依赖 | METADATA 无外部依赖；wheel 内 `cpp-httplib` MIT、`nlohmann/json` MIT，许可证均已读取 |
| 风险结论 | **放行，中等技术风险**。0.19.4 于审计日前两天上传，需性质测试。社区版 intermediate waypoints 会使用云 API，本项目明确禁止该模式。 |

阶段3实际使用结论：仅调用本地点到点 `Ruckig.calculate`/`Trajectory.at_time`，未使用intermediate waypoints或云API；Windows CPython 3.13下的20周期、限位和连续性性质测试已通过。未修改Ruckig源代码，依赖和许可证结论不变。

### pyglet 2.1.15

| 字段 | 结果 |
|---|---|
| 地址/固定版本 | https://pypi.org/project/pyglet/ / 2.1.15 |
| wheel / SHA-256 | `pyglet-2.1.15-py3-none-any.whl` / `8709131baf5e96c496d38197ff9f9207ad06f273c9694570008b145c58bf51ae` |
| 许可证 | BSD-3-Clause（wheel LICENSE 已检查） |
| 使用方式 | Windows 窗口、输入与 OpenGL 3D 渲染；纯 Python wheel |
| 修改/动态链接 | 不修改；调用系统图形 API |
| NOTICE | 无；保留 LICENSE |
| 必需传递依赖 | 无；wheel 未捆绑 DLL/PYD |
| 风险结论 | **放行，许可证低风险、开发工作量中等**。禁用不需要的媒体/FFmpeg 路径。 |

## 3. 已评估但排除

### Panda3D 1.10.16 + 内置 Bullet

Panda3D 主项目为 Modified BSD，官方提供 CPython 3.13 Windows wheel，且包含 `libpandabullet.dll`。但实际检查的 `panda3d-1.10.16-cp313-cp313-win_amd64.whl`（SHA-256 `0e505261bb58d8402d0099c291f1a3459acfdd38f3e7d666e72aa2e1ea5dc46f`）还包含 `fmodex64.dll`、`cg.dll`/`cgGL.dll`、多枚 FFmpeg DLL、DirectX DLL、OpenAL/Assimp 插件以及 Python 部署运行时。wheel 仅携带 Panda3D 主 BSD LICENSE，未携带足够的第三方许可证清单来证明这些二进制全部在白名单内。

结论：**排除官方 wheel**，原因是实际分发物含许可证未确认或可能不在白名单内的组件。源码裁剪构建理论上可只启用 OpenGL/Bullet/必要图像库，但会引入 Visual Studio、Panda 第三方包及逐组件审计，阶段0不批准下载或使用。

### Bullet / PyBullet 3.2.7

Bullet 官方源码默认 zlib，官方说明可在 Windows 编译。PyPI 当前 3.2.7 只发布 manylinux wheel和源码包，没有 Windows wheel，也没有 CPython 3.13 wheel。Windows A0需要本地 C++构建、Python扩展构建和对“特殊标记文件夹”的逐文件审计。

结论：**暂时排除 PyBullet**，不是许可证否决，而是 Windows 可复现安装和完整传递审计未达标。若自有基础物理不能满足阶段4验收，可单独立项审计/构建 Bullet 最小子集。

### Pinocchio / `pin` 4.1.0

PyPI 主许可证标为 BSD-3-Clause，但 4.1.0 没有 Windows wheel；必需依赖包括 cmeel、cmeel-boost、cmeel-urdfdom、coal 和 libpinocchio。Boost Software License 不在当前明确白名单内，且整条 cmeel 二进制链尚未逐项检查。

结论：**排除 A0**。Windows 二进制缺失、依赖链大、白名单存在明确疑问；自有六轴 FK/IK 更可控。

### `jsonschema` 4.26.0

主许可证 MIT，但必需依赖为 attrs、jsonschema-specifications、referencing、rpds-py；功能可由无必需依赖的 fastjsonschema 满足。

结论：**不采用**，原因是增加审计和锁定面，并非许可证冲突。

### NumPy / SciPy

当前 NumPy 2.5.1 的许可证表达式包含 BSD-3-Clause、0BSD、MIT、zlib、CC0-1.0；0BSD/CC0 未被需求白名单明确列出，Windows wheel 还需审计其二进制运行时。SciPy 会进一步扩大 BLAS/LAPACK 链。

结论：**A0不采用**。六轴矩阵、线性方程和基础物理使用小规模自有实现；若性能不足再请求扩大许可证白名单并重新审计。

### pytest / Ruff

pytest 9.1.1 主许可证 MIT，必需依赖的已查许可证也在白名单内；Ruff 0.15.22 主许可证 MIT，但其 Windows Rust 二进制的静态 crate 清单尚未完成逐项审计。

结论：阶段0测试使用标准库 `unittest`；pytest 可在后续单独放行，Ruff 暂不进入锁文件。pyproject 中保留 Ruff 规则只是配置文本，不构成引入二进制。

## 4. 运行时与素材

- 项目源码暂定 Apache-2.0，未复制第三方源码；`third_party/` 当前只含政策说明。
- CPython 使用 PSF License，需求白名单未列出 PSF。阶段0只调用用户已安装的解释器；是否允许随产品再分发必须人工确认。
- Tk/Tcl、MSVC runtime、Windows SDK、显卡驱动属于后续打包审计范围，不能因系统已有就忽略再分发义务。
- 机器人、输送线、箱体和传感器只使用项目代码生成基础几何，不下载模型、贴图、字体或音频素材。

## 5. 分发义务草案

阶段6生成 `THIRD_PARTY_NOTICES`，附上 pyzmq、libzmq、libsodium、Tornado、Lark、fastjsonschema、Ruckig/cpp-httplib/nlohmann、pyglet 的许可证。对于 MPL-2.0 的 libzmq，保留原许可证并提供与所分发二进制对应源码的获取说明。任何对 MPL 覆盖文件的修改必须以 MPL 提供该文件源码。

## 6. 阶段6打包工具门禁

| 候选项 | 核查版本/来源 | 许可证与技术结论 | A0决定 |
|---|---|---|---|
| PyInstaller | 6.21.0，官方许可证页 | 主体为 GPL-2.0，并附带应用分发例外；即使该例外通常允许分发生成物，项目规则仍明确禁止直接引入 GPL 工具。 | 排除，不进入构建或开发依赖。 |
| Nuitka | 2026-07-17 官方主分支许可证及用户手册 | 主许可证为 AGPL-3.0；同时 Python 3.13 的 Windows 编译器选择受限。 | 排除，不进入构建或开发依赖。 |
| CPython | 3.13.14 x64 | PSF License 不在本项目明确的再分发白名单中。 | 发布包不携带 Python；由部署电脑单独安装。 |
| 源码加离线 wheelhouse | 本项目 0.6.0-a0 | 发布包只包含项目源码、五个固定哈希的运行时 wheel、脚本和文档；安装到私有 `.runtime` 虚拟环境。 | 采用。无需 IDE、编译器或联网安装。 |

最终运行时 wheelhouse 仅含 `fastjsonschema==2.21.2`、`lark==1.3.1`、`pyglet==2.1.15`、`pyzmq==27.1.0`、`ruckig==0.19.4`，不含 pytest、Ruff、打包器或编译器。`tools/generate_third_party_notices.py` 从已安装发行版元数据和许可证文件生成 `THIRD_PARTY_NOTICES.txt` 与机器可读清单，并校验实际版本等于锁定版本。

pyzmq 27.1.0 wheel 内含 libzmq 4.3.5。分发时保留 MPL-2.0 文本，并在 NOTICE 中提供对应 libzmq 4.3.5 源码获取地址；本项目未修改 libzmq 覆盖文件。
