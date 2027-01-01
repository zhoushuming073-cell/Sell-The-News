# Sell the News Desktop 架构边界

## 分层

- **Renderer** `src/` 只负责视图状态、交互和派生展示。跨进程调用统一通过 `src/platform/command.ts`，组件不直接拼装 Tauri payload。
- **Native shell** `src-tauri/src/main.rs` 只负责生命周期、文件权限和命令注册。行情、研究、回测分别位于 `market.rs`、`research.rs`、`lab.rs`。
- **Local services** `research/` 和 `lab/` 是无状态 JSON 任务。输入从 stdin 读取，结果写 stdout，数据路径由 Rust 注入，服务不得接受调用方的任意路径。
- 综合研究层提供 `model_health`，用 PSI、均值偏移、样本量和校准偏差检查训练期与当前期的预测漂移。
- **Persistent state** 由 Rust 负责设置、行情源和 SQLite。长任务通过 `Lab` 队列管理，页面只轮询状态，不持有子进程句柄。

## 命令契约

命令分为 `research`、`lab`、`reversal` 三个带 `op/data` 的域，以及少量单一应用命令。Renderer 通过 `command()` 进入统一边界，错误带有域和操作上下文。新增命令需要同时补 Rust allow-list、JSON 输入校验和最小契约测试。

## 状态流

1. 页面创建请求并保存本地序号。
2. 命令边界发送一次 JSON 请求。
3. Rust 校验路径、数据源和进程权限，再交给本地 Python 服务。
4. 页面只接受当前序号的响应，切换页面或标的会丢弃过期响应。
5. 失败显示可读错误，长任务状态从 `lab list` 读取，退出时由 Rust 统一停止子进程。

## 可测试性约束

- Python 服务保持纯 JSON 输入输出，禁止隐式网络和调用方路径。
- 业务计算放在无副作用模块，给定快照必须产生确定结果。
- Rust 命令的 allow-list、沙箱策略和退出清理必须有回归测试。
- UI 测试优先验证命令参数与过期响应处理，避免依赖真实行情目录。

## 当前范围

本地纸面组合、回测和研究能力属于产品范围。真实券商下单、托管账户、交易所级行情和云端调度保留为接口骨架，不伪装成已实现功能。
