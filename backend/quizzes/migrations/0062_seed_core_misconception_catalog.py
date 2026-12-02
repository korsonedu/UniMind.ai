from django.db import migrations


# Initial catalog snapshot. Keep historical migrations independent of runtime catalog changes.
# Each row is (code, name, subject, topic, description).
CORE_ROWS = (
    (
        'fin_cashflow_t0_discount',
        '把第0期初始现金流误当成第1期进行折现，或在NPV计算中遗漏期初投入的负号',
        '金融431',
        '现金流折现与NPV',
        '净现值 折现 第0期 时间轴 期初投资 现金流时点',
    ),
    (
        'fin_duration_convexity_sign',
        '混淆麦考利久期与修正久期，或忽略利率上升时债券价格下跌的反向关系与凸性二阶项',
        '金融431',
        '债券久期与凸性',
        '久期 修正久期 凸性 利率变动 债券价格 票息 折现因子',
    ),
    (
        'fin_capm_beta_risk',
        '混淆系统性风险(β)与总风险(标准差σ)，在CAPM中错误使用标准差替代贝塔系数',
        '金融431',
        'CAPM与资产定价',
        'CAPM 贝塔 系统性风险 非系统性风险 期望收益率 市场风险溢价',
    ),
    (
        'fin_wacc_tax_shield',
        '计算WACC加权平均资本成本时忘记对债务成本乘以(1-T)税盾，或误用账面价值替代市场价值权重',
        '金融431',
        '资本成本与WACC',
        'WACC 加权平均资本成本 税盾 债务成本 股权成本 市值权重',
    ),
    (
        'fin_mm_leverage_value',
        '混淆无税MM定理与有税MM定理，错误认为财务杠杆在无税条件下能提升公司总价值',
        '金融431',
        '资本结构与MM定理',
        'MM定理 财务杠杆 资本结构 破产成本 权衡理论 税盾现值',
    ),
    (
        'fin_money_multiplier',
        '计算货币乘数时遗漏超额准备金率或现金漏损率，误用简单存款乘数1/rd',
        '金融431',
        '货币供给与货币乘数',
        '货币乘数 基础货币 法定准备金率 超额准备金 现金漏损率',
    ),
    (
        'fin_ppp_irp_parity',
        '混淆购买力平价(PPP)与利率平价(IRP)的升贴水方向，把高利率货币误判为远期升水',
        '金融431',
        '国际金融与汇率平价',
        '购买力平价 利率平价 远期汇率 升水 贴水 汇率决定',
    ),
    (
        'math_domain_neglected',
        '求解函数单调性、极值或对数/分式方程时忽略定义域限制，导致增根或区间错误',
        '高中数学',
        '函数与定义域',
        '定义域 对数真数大于零 分母不为零 单调区间 增根',
    ),
    (
        'math_derivative_extremum',
        "误把导数为零(f'(x0)=0)当成极值点的充分条件，未检验左右两侧导数变号",
        '高中数学',
        '导数与极值',
        '导数 极值点 驻点 变号 单调性 充分必要条件',
    ),
    (
        'math_inequality_sign_flip',
        '不等式两边同乘或同除负数时忘记改变不等号方向，或未对含参系数分类讨论正负',
        '高中数学',
        '不等式与代数变形',
        '不等号方向 负数 含参分类讨论 inequality sign flip negative',
    ),
    (
        'math_sequence_n1_check',
        '由前n项和Sn求通项an=Sn-S(n-1)时忘记单独验证n=1的情况',
        '高中数学',
        '数列通项与求和',
        '数列 通项公式 前n项和 Sn n=1 分段验证',
    ),
    (
        'math_probability_independence',
        '混淆互斥事件与相互独立事件，误将P(A∪B)=P(A)+P(B)用于非互斥事件或误用乘法公式',
        '高中数学',
        '概率与统计',
        '互斥 独立事件 条件概率 全概率 贝叶斯 排列组合',
    ),
    (
        'math_vector_angle_projection',
        '混淆向量数量积正负与夹角钝锐角关系，漏掉反向共线(180°)或同向共线(0°)的边界情形',
        '高中数学',
        '平面与空间向量',
        '向量 数量积 夹角 投影 钝角 共线 空间几何',
    ),
    (
        'phys_force_motion_aristotle',
        '误以为物体维持匀速直线运动需要外力作用，或混淆速度方向与加速度/合外力方向',
        '高中物理',
        '牛顿运动定律',
        '牛顿定律 合外力 加速度 匀速 惯性 受力分析',
    ),
    (
        'phys_friction_direction_max',
        '误把动摩擦因数直接用于静摩擦力计算，或误认为摩擦力方向总与物体运动方向相反',
        '高中物理',
        '摩擦力与受力分析',
        '静摩擦力 滑动摩擦力 相对运动趋势 受力分析',
    ),
    (
        'phys_conservation_condition',
        '忽略动量守恒或机械能守恒的适用条件，在有外力做功或非弹性碰撞时误套守恒公式',
        '高中物理',
        '动量与能量守恒',
        '动量守恒 机械能守恒 动能定理 非弹性碰撞 摩擦生热',
    ),
    (
        'phys_em_lenz_direction',
        '应用楞次定律或左手/右手定则时混淆磁场方向与磁通量变化方向，导致感应电流或安培力方向反向',
        '高中物理',
        '电磁感应与磁场',
        '楞次定律 磁通量 感应电流 安培力 洛伦兹力 左手定则 右手定则',
    ),
    (
        'gen_order_of_operations',
        '违反四则运算优先级(先乘除后加减/括号优先)，按从左到右顺序直接计算',
        '通用数学',
        '运算顺序',
        '运算顺序 括号 乘除 加减 order of operations PEMDAS BODMAS',
    ),
    (
        'gen_fraction_add_denom',
        '分数相加减时未先通分，直接把分子与分子、分母与分母分别相加',
        '通用数学',
        '分数运算',
        '分数 通分 分子 分母 fraction numerator denominator',
    ),
    (
        'gen_sign_distribution',
        '去括号或移项时漏改负号，或展开(a+b)^2时遗漏交叉项2ab',
        '通用数学',
        '代数展开与符号',
        '去括号 移项 负号 完全平方 分配律 distribute negative sign',
    ),
)


def seed_core_misconception_catalog(apps, schema_editor):
    catalog = apps.get_model('quizzes', 'MisconceptionCatalog')
    entries = catalog.objects.using(schema_editor.connection.alias)
    for code, name, subject, topic, description in CORE_ROWS:
        entries.update_or_create(
            code=code,
            defaults={
                'name': name,
                'subject': subject,
                'topic': topic,
                'description': description,
                'is_active': True,
            },
        )


class Migration(migrations.Migration):
    dependencies = [('quizzes', '0061_misconception_catalog_and_distractor_diagnosis')]

    operations = [
        migrations.RunPython(seed_core_misconception_catalog, migrations.RunPython.noop),
    ]
