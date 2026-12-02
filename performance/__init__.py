"""3 号 performance：七种策略统一绩效计算、客观标签与绘图。

模块边界
    - 只做表上绩效计算、标签分类和绘图；不读 xlsx、不调优化器、不接大模型；
    - 统一输入是 daily_portfolio.csv 的行（contract.DAILY_PORTFOLIO_FIELDS），
      基准账本与 5 号模型结果在这里对齐成同一种结构；
    - market_state_label 是 3 号独立客观分类，仅供事后分组对比，不进入模型输入。
"""
