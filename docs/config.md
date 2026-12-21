# 播报配置

在启动 VoxRelay 的目录里创建 UTF-8 编码的 `voxrelay.toml`。没有文件时，默认规则集「默认」保留原文，全局音色为晓晓，语速为 `+0%`。只想让默认播报套用内置「弹幕」时，写一行 `default = "弹幕"` 即可。

以下示例把「直播」设为默认规则集。全局设置写在第一个表头之前。

```toml
default = "直播"
voice = "zh-CN-YunxiNeural"
rate = "-5%"

[rulesets."直播"]
rate = "+20%"
strict = true
steps = [
    { old = "弹幕", new = "旦幕" },
    { old = "：", new = "" },
    { collapse = true },
]
```

步骤按数组顺序执行。这里会将 `弹幕：  欢迎来到 C++ 直播间！` 读作「旦幕 欢迎来到 C++ 直播间！」。开启严格模式后，任一步失败都会中止合成。

音色和语速分别优先使用客户端指定值，其次是规则集设置，最后是全局设置。省略字段可沿用内置值。要清除「弹幕」的内置提速，在 `[rulesets."弹幕"]` 下写 `rate = ""`。用 `steps = []` 清空全部步骤。

下一次合成请求会读取修改。配置有误时，终端会显示错误，服务继续使用上次有效的配置。修正并保存文件后即可恢复。

## 按来源选择规则集

在初始配置中加入以下内容，弹幕机用 GET 播报时会套用「弹幕」，Read Aloud 继续跟随默认规则集。将 `Stream` 换成弹幕机实际 User-Agent 开头的产品名，例如 `Stream/2.1 (Windows)` 填 `Stream`。若只想按请求方式识别，可删去 `product`。

```toml
[[sources]]
name = "直播间"
method = "GET"
product = "Stream"
ruleset = "弹幕"

[[sources]]
name = "Read Aloud"
method = "POST"
origin = "chrome-extension://hdhinadidafjejdhmfkjgnolgimiaplp"
```

每个来源名称须唯一。可选条件有请求方式、Origin、UA 产品名和附加请求头（例如 `headers = { X-Device = "A" }`）。只比较写出的条件，全部相符才命中。每个附加请求头各算一项。条件多的优先，同数时排在前面的优先。不会自动登记或按 IP 匹配。

请求带 `X-VoxRelay-Source` 时只按来源名称查找，名称未知则使用当前默认规则集。仅靠这个请求头识别时可省略所有条件，建议用便于放入请求头的英文名称。

省略 `ruleset` 表示跟随默认，写明 `ruleset = "默认"` 则始终绑定名为「默认」的规则集。多个来源可以绑定同一规则集。删除对应的 `[[sources]]` 段即可取消登记。
