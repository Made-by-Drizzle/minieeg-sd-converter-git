# MiniEEG V3 SD 卡数据转换器

本项目用于把 MiniEEG V3 从 SD 卡导出的 ZIP 文件转换成后续数据分析常用的 CSV 和 EDF 文件。

## 输出文件

- `*_uv.csv`：四通道微伏值，包含 `time_ms`、`CH1_uV`、`CH2_uV`、`CH3_uV`、`CH4_uV`
- `*_raw.csv`：兼容 APP 手动保存格式的原始有符号 16 位数据
- `*.edf`：四通道 EDF 文件，采样率 500 Hz
- `*_report.json`：元数据、segment、丢帧和削波校验报告

## 使用方法

```powershell
python convert_sd_zip.py "D:\data\task_000001.zip" -o "D:\data\converted"
```

也可以指定 APP 兼容 CSV 中的设备名称：

```powershell
python convert_sd_zip.py input.zip -o output --device-name "MiniEEG"
```

## 校验模式

脚本默认使用严格校验。发现 segment 不完整、帧头异常或帧序号不连续时会停止转换，避免生成看似连续但实际缺失的数据。

如果明确需要继续处理异常数据，可以使用：

```powershell
python convert_sd_zip.py input.zip -o output --allow-gaps
python convert_sd_zip.py input.zip -o output --allow-incomplete
```

异常信息会记录在 `*_report.json` 中。

## 环境要求

- Python 3.9 或更高版本
- 只使用 Python 标准库，不需要安装第三方依赖

## 数据说明

ZIP 内的多个 `seg_*.bin` 会按照编号顺序拼接成一个任务数据集。原始数据是四通道、500 Hz、每帧 14 个样本的有符号 16 位 scaled code。uV CSV 使用说明文档中的换算公式生成，EDF 保留原始 16 位数字值并在头部声明物理范围。
