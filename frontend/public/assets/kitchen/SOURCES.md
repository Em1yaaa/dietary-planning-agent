# 我的厨房 · 厨电产品图与热门型号来源

这些图片与型号来自方太官网（fotile.com）公开产品页，用于「我的厨房」里展示真实厨电外观、
以及添加设备时提供该品类的热门真实型号。图片已压缩为 webp（透明背景，长边 ≤ 560px），
本地随前端一起发布，不依赖外网。

- 生成脚本：`scripts/fetch_fotile_appliances.py`（重新抓取会覆盖本目录与
  `frontend/src/data/fotile-appliances.generated.ts`）
- 数据接口：`https://www.fotile.com/channelGoods/queryByProperty`（官网品类页使用的同一接口）

| 前端分类 | 官网品类页 | 收录型号 |
| --- | --- | --- |
| STEAM_OVEN 蒸烤一体机 | https://www.fotile.com/chanpin/568/ | ZK72-02-H1、ZK50-Y3、ZK50-K1、ZK50-03-TS1 |
| OVEN 烤箱 | https://www.fotile.com/chanpin/555/ | KQD62F-02-M1A、KQD65F-03-X20.i、KQD62F-C3T.i、KQD60F-EX1.i |
| STEAMER 蒸箱 | https://www.fotile.com/chanpin/554/ | SCD52-03-Z2.i、SCD52-03-X20.i、SCD48-C3T.i、SCD48-M1A.i |
| STOVE 灶具 | https://www.fotile.com/chanpin/486/ | JZT-03-TK7BS-12T、JZT-TK12-12T、JZT-TK11-12T、JZT-Y1-12T |
| FRIDGE 冰箱 | https://www.fotile.com/chanpin/3668/ | BCD-550W-S5E-YH、BCD-550W-S5E-YB、BCD-550W-S3E-YH、BCD-550W-S1E-YB |
| OTHER 其他设备 | https://www.fotile.com/chanpin/1661/ · /548/ · /556/ | JBCD7E-04-W1Max、JBCD7E-04-J1S、ZTD160H-02-JP10Pro、W20800SP-02-X20 |

型号下拉只是「建议值」，用户可以手动填写自己的型号；卡片会优先匹配具体型号的图片，
匹配不到时回退到该品类的热门型号图。
