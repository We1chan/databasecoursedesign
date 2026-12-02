-- 北京：北邮本科教务学生端默认节次模式。海南：黎安试验区公共教学空间统一节次。
-- https://jwgl.bupt.edu.cn/jsxsd/framework/xsMain_bjyddx.jsp
-- https://gla-hn.uestc.edu.cn/__local/F/EC/41/8A6DA64905B51C4C73A71FB7D8C_B11AAFFC_35E33.pdf#page=3
SET NAMES utf8mb4;
START TRANSACTION;
INSERT INTO campus(campus_code,campus_name) VALUES
('MAIN','校本部'),('SHAHE','沙河校区'),('HAINAN','海南校区')
ON DUPLICATE KEY UPDATE campus_name=VALUES(campus_name);
INSERT INTO period_time(campus_code,period_no,starts_at,ends_at) VALUES
('MAIN',1,'08:00','08:45'),
('MAIN',2,'08:50','09:35'),
('MAIN',3,'09:50','10:35'),
('MAIN',4,'10:40','11:25'),
('MAIN',5,'11:30','12:15'),
('MAIN',6,'13:00','13:45'),
('MAIN',7,'13:50','14:35'),
('MAIN',8,'14:45','15:30'),
('MAIN',9,'15:40','16:25'),
('MAIN',10,'16:35','17:20'),
('MAIN',11,'17:25','18:10'),
('MAIN',12,'18:30','19:15'),
('MAIN',13,'19:20','20:05'),
('MAIN',14,'20:10','20:55'),
('SHAHE',1,'08:00','08:45'),
('SHAHE',2,'08:50','09:35'),
('SHAHE',3,'09:50','10:35'),
('SHAHE',4,'10:40','11:25'),
('SHAHE',5,'11:30','12:15'),
('SHAHE',6,'13:00','13:45'),
('SHAHE',7,'13:50','14:35'),
('SHAHE',8,'14:45','15:30'),
('SHAHE',9,'15:40','16:25'),
('SHAHE',10,'16:35','17:20'),
('SHAHE',11,'17:25','18:10'),
('SHAHE',12,'18:30','19:15'),
('SHAHE',13,'19:20','20:05'),
('SHAHE',14,'20:10','20:55'),
('HAINAN',1,'08:00','08:45'),
('HAINAN',2,'08:50','09:35'),
('HAINAN',3,'09:50','10:35'),
('HAINAN',4,'10:40','11:25'),
('HAINAN',5,'14:00','14:45'),
('HAINAN',6,'14:50','15:35'),
('HAINAN',7,'15:50','16:35'),
('HAINAN',8,'16:40','17:25'),
('HAINAN',9,'19:30','20:15'),
('HAINAN',10,'20:20','21:05'),
('HAINAN',11,'21:10','21:55')
ON DUPLICATE KEY UPDATE starts_at=VALUES(starts_at), ends_at=VALUES(ends_at);
COMMIT;
