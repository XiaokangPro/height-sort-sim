# 有限 ST/SCL 子集

## 1. 实现状态与明确边界

词法不区分关键字大小写；标识符保留原拼写但符号查找不区分大小写。支持 `BOOL`、`INT`、`REAL`，`TRUE/FALSE`，`:=`，`IF/THEN/ELSIF/ELSE/END_IF`，`AND/OR/NOT`，`= <> < <= > >=`，简单程序块、`R_TRIG/F_TRIG`、`SET/RESET` 和 `//`、`(* ... *)` 注释。

程序外壳及变量区语法为：

```iecst
PROGRAM ProgramName
VAR_INPUT
  input_name : BOOL;
END_VAR
VAR_OUTPUT
  output_name : INT;
END_VAR
VAR
  internal_name : REAL;
END_VAR
(* statements *)
END_PROGRAM
```

同一个变量段内允许一行声明多个同类型变量，例如 `a : BOOL; b : BOOL;`。输入区由通信/测试在扫描前写入，ST程序不得给 `VAR_INPUT` 赋值、SET或RESET；输出区和内部区由程序写入。所有变量在装载或复位时初始化为 `FALSE`、`0` 或 `0.0`。

运算优先级从高到低：括号/字面量/变量、`NOT`、数值比较、`AND`、`OR`。A0不做隐式 BOOL/数值转换；`INT` 到 `REAL` 只在比较或 REAL 赋值时允许拓宽。

## 2. 扫描语义

一个 PLC scan 依次完成：采样输入快照、按 IR 顺序计算表达式与边沿调用、立即提交赋值、生成输出/内部变量快照、写入JSONL扫描日志。赋值在同一扫描内立即对后续 IR 可见。通信线程只更新“下一扫描输入”，不能在扫描中途修改活动输入映像。

`R_TRIG(x)` 在当前 `x=TRUE` 且该实例上一扫描为 FALSE 时为 TRUE；`F_TRIG` 相反。每个调用点拥有稳定的隐藏状态槽。复位程序时清空边沿历史。

`SET q` 等价于把 BOOL `q` 置 TRUE，`RESET q` 置 FALSE。若同一扫描内两者都执行，按 IR 程序顺序最后一次动作生效；转换器必须保留顺序并发出诊断。

## 3. 明确不支持

循环、数组、结构体、指针、函数重载、定时器/计数器、CASE、FOR/WHILE、任意函数调用、浮点特殊值、I/O 地址语法、完整 IEC 61131-3 类型系统和厂商扩展均不在 A0。

解析器遇到不支持语法必须给出行列和原因，不能静默忽略。生成器只保证对规范化 IR 输出语义等价文本，不保留原注释或排版。

固定扫描控制器从 `config/runtime.json` 读取 `plc_scan_period_ms`，当前为20 ms。支持 `RUNNING`、`PAUSED`、`FAULT`、`STOPPED`，并提供运行、暂停、暂停态单步、复位和优雅停止。扫描异常不会被吞掉，而是记录错误并进入 `FAULT`。

## 4. 诊断

词法、语法、未知变量、重复声明、只读输入写入、类型错误都会抛出 `PLCCompileError`，其中包含从1开始的行号和列号。PLC窗口会定位并高亮对应行。生成器输出规范化ST，不承诺保留原注释、空白或大小写。

## 5. 已运行的高度分拣基准程序

```iecst
PROGRAM HeightSort
VAR_INPUT
  height_high : BOOL;
  loading_complete : BOOL;
  robot_ready : BOOL;
  robot_done : BOOL;
  target_reached : BOOL;
END_VAR
VAR_OUTPUT
  program_no : INT;
  sort_left : BOOL;
  sort_right : BOOL;
  start_robot : BOOL;
  cycle_complete : BOOL;
END_VAR
VAR
  decision_active : BOOL;
END_VAR

IF R_TRIG(loading_complete) AND robot_ready THEN
  IF height_high THEN
    program_no := 1;
    sort_right := TRUE;
    sort_left := FALSE;
  ELSE
    program_no := 2;
    sort_left := TRUE;
    sort_right := FALSE;
  END_IF;
  SET start_robot;
  SET decision_active;
END_IF;

IF decision_active AND robot_done AND target_reached THEN
  SET cycle_complete;
  RESET start_robot;
  RESET decision_active;
END_IF;
END_PROGRAM
```

该程序位于 `plc_app/examples/height_sort.st`。`trace_id`、`box_id` 和目标方向一致性由PLC通信服务在进入输入映像前校验，因为有限ST子集不支持字符串。程序号1固定表示右侧，程序号2固定表示左侧。PLC服务只在 `robot_done` 与匹配的 `target_reached` 同时为TRUE后发布一次 `cycle.complete`。

这只是项目定义的有限ST/SCL子集，不是完整IEC 61131-3实现，也不应作为真实安全PLC运行时使用。
