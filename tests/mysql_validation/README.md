# MySQL 模拟数据测试

在 Windows 安装 Python 3 和 MySQL Server 8.0（实测 8.0.45），将 git、mysqld、mysql 和 mysqladmin 加入 PATH。在仓库根目录运行：

```powershell
python tests/mysql_validation/verify.py --scale
```

脚本从当前提交读取 sql/02-schema.sql，新建临时实例，通过 Windows 共享内存连接。结束时关闭实例并清理临时数据。省略 --scale 可单独运行基础检查。

seed.sql 构造教师名单、成绩发布与评教等基础场景。scale.sql 将样本扩展至 500 人，验证脚本再用 20 个独立连接竞争最后一个名额，并核对选课明细与计数。scale-run.txt 保存本次完整输出。执行计划耗时随环境变化。
