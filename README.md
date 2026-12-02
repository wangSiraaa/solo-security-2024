# Release Change Register

离线配置变更登记原型。运维员可读取某演练场实际应用的有效配置，也可预览一份提案对各配置项的改动。两条命令均只读本地 JSON。所带场地和配置都是自编的演示数据。

运行需 Python 3.10 或更新版本，仅用标准库。

```sh
python3 -m changebook examples/catalog.json show practice
python3 -m changebook examples/catalog.json preview examples/proposal.json
```

配置目录为每项记录负责方、类型和默认值。场地自己的覆盖值优先于默认值。提案给出目标场地和要改的值，预览列出当前值、拟变的值和负责方。输入引用不存在的配置项、场地或类型错误时拒绝。保存目录或预览不会触发对其它程序的调用。
