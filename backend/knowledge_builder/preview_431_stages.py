"""Authored stage scripts for the 431 Focus Mode preview."""

PREVIEW_PROJECT = '金融431·货银核心'
PREVIEW_KEY = 'finance_431_stage_preview'

PREVIEW_431_STAGES = {
    'B001b': {
        'schema_version': 'v2',
        'stages': [
            {
                'kind': 'scenario_duel',
                'prompt': '官价 1 金 = 15 银，但市面银价跌到 1 金 = 16 银。\n买东西你会先花哪一种？',
                'subtitle': '你兜里同时揣着金币和银币，商家依法两种都得按 1:15 收。',
                'options': [
                    {'id': 'gold', 'icon': '🪙', 'title': '先花金币',
                     'desc': '金币值钱，直接拿去按官价 1:15 结账省事', 'is_optimal': False},
                    {'id': 'silver', 'icon': '⚪', 'title': '先花银币，把金币藏起来',
                     'desc': '官价高估了银币，花银币买货、留金币去市面换 16 银', 'is_optimal': True},
                ],
                'reason_gate': {
                    'question': '市面上被大家疯狂花出去的「劣币」，到底“劣”在哪？',
                    'options': [
                        {'id': 'purity', 'label': '因为银币成色更差、含金属纯度低，所以叫劣币',
                         'is_correct': False, 'misconception_tag': '把成色差误作劣币的定义'},
                        {'id': 'overvalued', 'label': '它的法定比价被高估了（实际价值 < 官价）', 'is_correct': True},
                    ],
                },
                'reveal': {
                    'summary': '复本位制下，法定比价偏离市场比价时，人们花掉被高估的劣币，囤起或熔掉被低估的良币。这就是劣币驱逐良币。',
                    'inline_terms': [
                        {'term': '法定比价', 'definition': '法律规定的两种金属货币的兑换比例，例如 1 金 = 15 银。市价可以随供求变化，官价由制度规定。'},
                        {'term': '劣币驱逐良币', 'definition': '又称格雷欣法则。两种货币均可按官价支付时，人们倾向于花掉实际价值低于官价的货币，留住实际价值高于官价的货币。'},
                    ],
                    'left_title': '⚪ 银币（法定高估）',
                    'right_title': '🪙 金币（法定低估）',
                    'compare_rows': [
                        {'dim': '角色定位', 'left': '劣币（实际不值官价）', 'right': '良币（实际更值钱）'},
                        {'dim': '持有人行为', 'left': '优先拿去花掉', 'right': '藏抽屉 / 熔掉 / 运出国'},
                        {'dim': '市场结局', 'left': '挤满流通市场', 'right': '退出日常流通'},
                    ],
                    'folded_narration': (
                        '想象古代市场，官价 1 金换 15 银，但市面银价跌到 16 银才换 1 金。'
                        '如果你按官价拿 1 枚金币去买货，只买到 15 银的货，白亏 1 银。'
                        '反过来，拿 15 枚银币就能按官价买走同样的货。套利驱动下，人们花银币、囤金币，'
                        '银币就把金币挤出了日常流通。'
                    ),
                },
            },
            {
                'kind': 'balance_sim',
                'preset_engine': 'gresham_ratio',
                'title': '切换市场比价，观察谁被挤出流通池',
                'subtitle': '官方法定比价锁定在 1 金 = 15 银。点击下方不同市场行情，看套利怎么瞬间逆转“良币”与“劣币”身份。',
                'official_label': '1 金 = 15 银',
                'initial_preset': 1,
                'presets': [
                    {
                        'label': '⚖️ 市场 1:15（平衡）',
                        'params': {'official_ratio': 15, 'market_ratio': 15},
                        'headline': '官价 = 市价（1:15）→ 金银并行流通，无套利空间',
                        'hoard_text': '⚖️ 无人囤积',
                        'dominant_text': '🪙 + ⚪ 共同流通',
                        'loss_text': '{percent}%（完全均衡）',
                    },
                    {
                        'label': '📉 银价跌至 1:16',
                        'params': {'official_ratio': 15, 'market_ratio': 16},
                        'headline': '银币被法定高估 → 银币（劣币）驱逐金币（良币）',
                        'hoard_text': '🪙 金币退出流通',
                        'dominant_text': '⚪ 银币（法定高估）',
                        'loss_text': '亏 {difference} 份银子（{percent}%）',
                    },
                    {
                        'label': '📈 银价涨至 1:14',
                        'params': {'official_ratio': 15, 'market_ratio': 14},
                        'headline': '身份瞬间逆转！金币被法定高估 → 金币驱逐银币',
                        'hoard_text': '⚪ 银币退出流通',
                        'dominant_text': '🪙 金币（此时反成劣币！）',
                        'loss_text': '亏 {difference} 份银子（{percent}%）',
                    },
                ],
            },
            {
                'kind': 'spot_the_trap',
                'title': '换个现代壳子，再抓出学霸笔记里的 1 个致命坑',
                'transfer_check': {
                    'prompt': '某国实行固定官价 1 美元 = 6 元，但黑市涨到 1 美元 = 7.5 元。若居民能按官价用两种货币支付，会把哪种钱藏起来？',
                    'options': [
                        {
                            'id': 'dollar',
                            'label': '藏起美元（实际更值钱的“良币”），只用本币按官价支付',
                            'is_correct': True,
                            'feedback': '✅ 迁移成功！美元实际值 7.5 元，却只能按 6 元支付。居民会囤美元、花本币。',
                        },
                        {
                            'id': 'local',
                            'label': '藏起本币，大量拿美元去按 1:6 官方汇率结账',
                            'is_correct': False,
                            'feedback': '再想一下：把实际值 7.5 元的美元按 6 元花出去，每花 1 美元就白亏 1.5 元。再选一次。',
                        },
                    ],
                },
                'trap_passage': {
                    'segments': [
                        {'id': 'intro', 'text': '在双本位制下，', 'is_bug': False, 'clickable': False},
                        {'id': 'legal-tender', 'text': '金银两种货币同时具备无限法偿能力', 'is_bug': False},
                        {'id': 'mechanism', 'text': '。当市场比价偏离法定比价时，会触发格雷欣法则——',
                         'is_bug': False, 'clickable': False},
                        {'id': 'purity', 'text': '所谓“劣币”，是指铸造成色低劣、磨损严重的金属币', 'is_bug': True,
                         'fix_note': '所谓“劣币”，在这里指法定比价被高估、实际价值低于官价的货币。市场比价逆转时，纯金也可能变成劣币。'},
                        {'id': 'consequence', 'text': '，它会把实际价值更高的良币逐出流通领域。',
                         'is_bug': False, 'clickable': False},
                        {'id': 'history', 'text': '这也是后来复本位制向金本位制演进的重要原因之一', 'is_bug': False},
                        {'id': 'period', 'text': '。', 'is_bug': False, 'clickable': False},
                    ],
                },
            },
        ],
    },
    'B001c': {
        'schema_version': 'v2',
        'stages': [
            {
                'kind': 'asset_sort',
                'prompt': '把这 3 项资产点选放进最窄的货币层次',
                'subtitle': '先点选下方资产，再点它所属的层次桶（判断标准：能不能直接买菜或转账）。',
                'buckets': [
                    {'id': 'm0', 'title': 'M0（最活跃）', 'sub': '随手就能花，流动性最强'},
                    {'id': 'm1', 'title': 'M1（狭义货币）', 'sub': 'M0 + 可直接签发支票或支付的存款'},
                    {'id': 'm2', 'title': 'M2（广义货币）', 'sub': 'M1 + 准货币（储蓄、定期等）'},
                ],
                'items': [
                    {'id': 'cash', 'label': '💵 流通中的现金', 'target_bucket_id': 'm0',
                     'wrong_hint': '现金随手就能花。找只统计流通中现金的最窄一层。'},
                    {'id': 'demand', 'label': '🏢 企业活期存款', 'target_bucket_id': 'm1',
                     'wrong_hint': '企业活期存款可以直接转账。找比现金多纳入可直接支付存款的那一层。'},
                    {'id': 'time', 'label': '🏦 居民定期存款', 'target_bucket_id': 'm2',
                     'wrong_hint': '居民定期存款通常要到期或提前支取才能支付。找纳入准货币的那一层。'},
                ],
            },
        ],
    },
}

# Blocks use the demo's own codes. The published full 431 tree assigns B001a and B001c
# to different concepts.
PREVIEW_431_BLOCKS = {
    'B001a': {
        'title': '货币起源与交易成本',
        'question': '引入货币如何降低物物交换的交易成本？',
        'goal': '解释双重巧合，并计算引入一种通用货币后直接报价数的变化。',
        'summary': '物物交换的双重巧合 → 一般等价物减少直接交换比率',
    },
    'B001b': {
        'title': '货币制度演变与格雷欣法则',
        'question': '官价偏离市价以后，人们会先花掉哪种货币？',
        'goal': '用法定比价与市场比价判断哪种货币会退出流通。',
        'summary': '先押注 → 拨动比价天平 → 双轨汇率迁移与抓虫排雷',
        'takeaway': '两种货币都能按官价支付时，人们倾向于花掉被高估的货币，留住实际价值更高的货币。',
    },
    'B001c': {
        'title': '货币层次划分（M0 / M1 / M2）',
        'question': '现金、活期和定期存款各在哪个最窄的货币层次里？',
        'goal': '按流动性将现金、企业活期存款和居民定期存款放入相应层次。',
        'summary': '动手归类现金、企业活期存款和居民定期存款',
        'takeaway': '流通中的现金属于 M0，企业活期存款从 M1 起纳入，居民定期存款从 M2 起纳入。',
    },
    'B002': {
        'title': '利率决定理论与期限结构',
        'question': '货币供求与未来利率预期如何影响收益率曲线？',
        'goal': '区分短期利率的决定机制与不同期限利率之间的关系。',
        'summary': '比较流动性偏好与可贷资金模型，理解收益率曲线',
    },
    'B003': {
        'title': '存款货币创造与货币乘数',
        'question': '准备金与现金漏损如何改变存款货币创造？',
        'goal': '用准备金率和现金漏损解释基础货币扩张的传导。',
        'summary': '用法定准备金率、超额准备金率和现金漏损分析货币乘数',
    },
}

PREVIEW_431_EDGES = [
    {'from_block': 'B001b', 'to_block': 'B002', 'rationale': '理解货币制度后，进一步学习货币市场的利率。'},
    {'from_block': 'B002', 'to_block': 'B003', 'rationale': '理解货币市场后，进一步学习银行体系如何创造存款货币。'},
]
