"""文本类节点：内联文本预览（不设 OUTPUT_NODE）与提示词随机取词。

两者都是纯文本工具、不涉及元数据；节点内取舍见各自的类 docstring 与 `docs/DESIGN.md`。
"""
import logging
import random


# ======================================================================== 文本类节点
class PreviewTextPassthrough:
    """预览第二个字符串、透传第一个字符串的**内联**文本预览节点（不设 OUTPUT_NODE）。

    与普通「预览文本」终端节点不同，本节点**不设 `OUTPUT_NODE`**，且有一个被下游消费的透传输出，
    所以它只会在**所属分支被真正执行时**才运行并刷新预览，**不会**作为终端节点把上游（如 LLM 节点）
    强制拉起。适用于「lazy switch + LLM 显示思考内容」场景：当思考内容所在分支未被选中时，
    本节点不执行，LLM 也就不会被不必要地激活。

    注意：透传输出**必须接入图**（被下游消费），否则本节点没有任何下游、永远不会被执行。

    前端显示逻辑在 `web/metadata_tools.js`（注册 onExecuted 消费 `ui.text`）。
    """

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "passthrough": (
                    "STRING",
                    {
                        "default": "",
                        "multiline": False,
                        "tooltip": "第一个字符串：原样透传到输出，用于把本节点接入主执行路径。",
                    },
                ),
                "preview": (
                    "STRING",
                    {
                        "default": "",
                        "multiline": False,
                        "tooltip": "第二个字符串：仅在本节点被执行时预览显示，不会因此强制其上游执行。",
                    },
                ),
            },
        }

    RETURN_TYPES = ("STRING",)
    RETURN_NAMES = ("passthrough",)
    FUNCTION = "run"
    CATEGORY = "text/preview"
    # 刻意不设置 OUTPUT_NODE：避免成为终端节点而强制上游执行。

    def run(self, passthrough, preview):
        return {
            "ui": {"text": [preview if preview is not None else ""]},
            "result": (passthrough,),
        }


class RandomPromptPicker:
    """从一整段提示词里随机抽取若干条目并重新拼接。

    就是下面这段逻辑的节点化：

        a = input()                                                 # 整段提示词
        b = a.split(input(symbol))                                  # 按分隔符切分
        b = list(set(b))                                            # 去重
        return ",".join(random.sample(b, randint(input(min), input(max))))

    与上式一致之处：按分隔符切分 → 去重 → 随机抽 k 个（k 在 min~max 之间）→ 拼接。
    刻意增强的几点（都能关闭或调整，默认行为与上式等价）：

    - **去重保序**：用 `dict.fromkeys` 而非 `set`。抽样结果本身是随机的，二者「集合」完全相同；
      但 `set` 的迭代顺序受 `PYTHONHASHSEED` 影响、跨进程不稳定，改用保序去重才能让
      「相同 seed → 相同结果」成立。
    - **数量自动夹取**：`min/max` 先排序、取非负，再夹到 `[0, 池大小]`。原式在
      `randint(min,max) > len(b)` 时 `random.sample` 会直接抛 `ValueError`，这里改为夹取。
    - **分隔符留空 = 按空白切分**（等价 `str.split()`，对连续空格/换行/制表符都友好）。
    - **`seed`**：`>= 0` 可复现；`< 0` 用系统熵真随机。ComfyUI 会缓存节点输出，没有
      `control_after_generate` 的随机节点第二次进队列不会重新执行、看起来「卡住不动」，
      所以 `seed` 开了 `control_after_generate`（前端默认 randomize）。

    纯文本工具，不涉及元数据；设计取舍见 `docs/DESIGN.md` §18。
    """

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "text": (
                    "STRING",
                    {
                        "default": "",
                        "multiline": True,
                        # 关掉「动态提示词」开关：本节点自己就是随机抽样，且要原样保留花括号内容
                        "dynamicPrompts": False,
                        "tooltip": "整段提示词。默认用英文逗号分隔；换行、空格分隔的写法请配合 symbol。",
                    },
                ),
                "symbol": (
                    "STRING",
                    {
                        "default": ",",
                        "multiline": False,
                        "tooltip": "切分用的分隔符（按整串匹配，支持多字符）。留空则按任意空白切分。",
                    },
                ),
                "min_count": (
                    "INT",
                    {
                        "default": 1,
                        "min": 0,
                        "max": 4096,
                        "step": 1,
                        "tooltip": "最少抽取几条。与 max_count 写反了会自动交换；超过条目总数会夹取。",
                    },
                ),
                "max_count": (
                    "INT",
                    {
                        "default": 1,
                        "min": 0,
                        "max": 4096,
                        "step": 1,
                        "tooltip": "最多抽取几条。实际条数是 [min_count, max_count] 内的随机整数。",
                    },
                ),
                "seed": (
                    "INT",
                    {
                        "default": -1,
                        "min": -1,
                        "max": 0x7FFFFFFFFFFFFFFF,
                        "control_after_generate": True,
                        "tooltip": ">=0 时结果可复现；-1 表示每次都用系统熵真随机。",
                    },
                ),
                "unique": (
                    "BOOLEAN",
                    {
                        "default": True,
                        "tooltip": "去重后再抽取（等价 list(set(b))）。关掉则允许抽到重复条目。",
                    },
                ),
                "trim": (
                    "BOOLEAN",
                    {
                        "default": True,
                        "tooltip": "去掉每条首尾空白；空条目始终会被丢弃。",
                    },
                ),
                "join_symbol": (
                    "STRING",
                    {
                        "default": ",",
                        "multiline": False,
                        "tooltip": "输出拼接符（等价 ','.join(...)）。",
                    },
                ),
            }
        }

    RETURN_TYPES = ("STRING", "INT")
    RETURN_NAMES = ("result", "count")
    FUNCTION = "pick"
    CATEGORY = "text/random"

    def pick(
        self,
        text,
        symbol=",",
        min_count=1,
        max_count=1,
        seed=-1,
        unique=True,
        trim=True,
        join_symbol=",",
    ):
        raw = "" if text is None else str(text)
        sep = "" if symbol is None else str(symbol)

        # 分隔符留空 → 按任意空白切分（str.split() 的语义）
        items = raw.split() if sep == "" else raw.split(sep)
        if trim:
            items = [item.strip() for item in items]
        items = [item for item in items if item != ""]

        pool = list(dict.fromkeys(items)) if unique else list(items)
        if not pool:
            logging.warning(
                "RandomPromptPicker: 切分后没有可用条目（text 为空或全是分隔符），输出空字符串。"
            )
            return ("", 0)

        # 与 min/max 写反、写负数、写得比池子还大都不报错，一律夹取（random.sample 越界会抛 ValueError）
        low = min(int(min_count), int(max_count))
        high = max(int(min_count), int(max_count))
        low = min(max(low, 0), len(pool))
        high = min(max(high, 0), len(pool))

        rng = random.Random() if seed is None or int(seed) < 0 else random.Random(int(seed))
        count = rng.randint(low, high)
        picked = rng.sample(pool, count)

        joiner = "," if join_symbol is None else str(join_symbol)
        return (joiner.join(picked), count)
