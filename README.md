# Release Change Register

离线配置登记原型，含两部分：

1. **配置变更预览**（原有）：读取演练场的有效配置，预览一份提案对各配置项的改动，只读本地 JSON。
2. **验样室封盒与保管链登记**（新增）：登记见证封封盒方案、实际消耗的封条编号、盒内所放试片、启封与交接的时间和经办人，并按“真正连续的保管事实”给出出库举证。

运行需 Python 3.10 或更新版本，仅用标准库。

## 配置变更预览

```sh
python3 -m changebook examples/catalog.json show practice
python3 -m changebook examples/catalog.json preview examples/proposal.json
```

配置目录为每项记录负责方、类型和默认值。场地自己的覆盖值优先于默认值。提案给出目标场地和要改的值，预览列出当前值、拟变的值和负责方。输入引用不存在的配置项、场地或类型错误时拒绝。

## 验样室登记

小型验样馆只收塑料演示片。见证封带独立编号，贴封后登记入哈希链账本；一旦启封即作废，只能贴一枚全新编号的封，重贴同号不能恢复原证据。内盒必须先有自己的有效封装才能装入外箱；开外箱只断外箱封，不能据此断定内盒也曾打开。许可证上仍写“原箱”不代表原封保证仍然有效——保管历史一旦中断就不能续接。

```sh
# 场地与封条存量（seal_budget 即本班可独立验认的封数）
python3 -m changebook --room examples/room.json room

# 1. 登记尚未结清的原封委托
python3 -m changebook --room examples/room.json --journal run.jsonl register examples/plan_split.json

# 2. 只读预览：能保证什么、拒绝什么、与桌上其它委托是否冲突
python3 -m changebook --room examples/room.json --journal run.jsonl plan-preview examples/plan_split.json

# 3. 实际动封：按物理顺序追加“贴封→装盒→入箱”事件（原子提交）
python3 -m changebook --room examples/room.json --journal run.jsonl commit examples/plan_split.json

# 4. 业主亲自到场授权（open 启封 / unopened 未开交付），授权一次性
python3 -m changebook ... grant A-1 CASE-YI BX-1 open

# 5. 合法保管嘱托“暂不准动这一原封”，未解除前出库卡也不能抢开
python3 -m changebook ... hold H-1 CASE-YI "暂不准动这一原封"
python3 -m changebook ... release-hold H-1

# 6. 启封、换新封、交接、未开交付、结案
python3 -m changebook ... open-box BX-1 CASE-YI clerk-wang A-1
python3 -m changebook ... reseal BX-1 WS-03 CASE-YI clerk-wang
python3 -m changebook ... handover P1 CASE-YI clerk-wang A-2 --to-party buyer-yi
python3 -m changebook ... deliver-unopened CASE-YI P2 clerk-wang A-3
python3 -m changebook ... close CASE-YI

# 7. 出库举证与跨案号查询（可从另一业主的案号查保证是否还在）
python3 -m changebook ... trace P1
python3 -m changebook ... release-check CASE-YI P1
python3 -m changebook ... report CASE-YI

# 8. 账本哈希链校验；任何事件被改写都会失败
python3 -m changebook ... verify
```

### 规则如何落地

| 题面要求 | 程序事实 |
| --- | --- |
| 见证封独立编号，拆开只能贴新封 | 封条编号全局唯一，`open-*` 事件将其置为 broken 且永不释放；再用同号被拒 |
| 内盒先封后入外箱 | 计划校验要求入箱的每个 box 在同案中先有 `seal_applied` |
| 开外箱不能断定内盒开过 | 外箱启封只断外箱封；内盒的 `initial_seal` 保证仍为 alive |
| 中断的保管历史不能续接 | 启封后原保证死亡，`reseal` 另起一段 `reseal` 证据，不恢复原封 |
| 出库须举连续保管事实 | `release-check` 只在存在活着的封盒/整箱段时允许未开交付，并给出 basis |
| 嘱托优先于出库卡 | active hold 阻断一切启封、交接与未开交付，须先 `release-hold` |
| 两封当班不能接足四份承诺 | `seal_budget` 按本班已发出封数封顶；整箱与分件委托在共享试片上互斥，预览列出冲突 |
| 办完从另一案号查保证 | `report` 不限制调用方，按案号返回保证存活、嘱托和各件连续段 |
| 重办不能靠重贴同号恢复证据 | 重办须新案号、新封号；旧的启封记录保留在链上，哈希校验仍通过 |

完整叙事演示（普通打样单、篡改历史、嘱托阻断、外箱/内盒、两封当班、互斥委托、重办）：

```sh
python3 -m examples.scenario
```

回归测试：

```sh
python3 -m unittest discover -s tests -v
```

保存目录或预览不会触发对其它程序的调用；所有状态都由账本事件重放得到。
