START TRANSACTION;
INSERT INTO deferral_req (enrollment_id,exam_period,reason,evidence_ref)
 VALUES (6,'BEGINNING',CHAR(9,10,13 USING utf8mb4),'demo-proof');
INSERT INTO deferral_req (enrollment_id,exam_period,reason,evidence_ref)
 VALUES (6,'BEGINNING','Sample reason',CONCAT(_utf8mb4 0xE38080,CHAR(9 USING utf8mb4)));
ROLLBACK;
