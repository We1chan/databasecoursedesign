-- MySQL 8.0 synthetic exam module test snapshot. Import into a fresh, empty schema.
-- Source DDL baseline: 8fe4961190cc6f609b4c89d9d2ed83786f284545. Contents generated from tests/exam_module/fixtures.sql and verify.py.
-- Client configuration and accounts for connecting to a server are external to this snapshot.


/*!40101 SET @OLD_CHARACTER_SET_CLIENT=@@CHARACTER_SET_CLIENT */;
/*!40101 SET @OLD_CHARACTER_SET_RESULTS=@@CHARACTER_SET_RESULTS */;
/*!40101 SET @OLD_COLLATION_CONNECTION=@@COLLATION_CONNECTION */;
/*!50503 SET NAMES utf8mb4 */;
/*!40103 SET @OLD_TIME_ZONE=@@TIME_ZONE */;
/*!40103 SET TIME_ZONE='+00:00' */;
/*!40014 SET @OLD_UNIQUE_CHECKS=@@UNIQUE_CHECKS, UNIQUE_CHECKS=0 */;
/*!40014 SET @OLD_FOREIGN_KEY_CHECKS=@@FOREIGN_KEY_CHECKS, FOREIGN_KEY_CHECKS=0 */;
/*!40101 SET @OLD_SQL_MODE=@@SQL_MODE, SQL_MODE='NO_AUTO_VALUE_ON_ZERO' */;
/*!40111 SET @OLD_SQL_NOTES=@@SQL_NOTES, SQL_NOTES=0 */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `admin_class` (
  `class_no` char(10) NOT NULL,
  `major_code` varchar(16) NOT NULL,
  `entry_year` smallint unsigned NOT NULL,
  `class_name` varchar(100) NOT NULL,
  PRIMARY KEY (`class_no`),
  KEY `ix_class_major_year` (`major_code`,`entry_year`),
  CONSTRAINT `admin_class_ibfk_1` FOREIGN KEY (`major_code`) REFERENCES `major` (`major_code`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

/*!40000 ALTER TABLE `admin_class` DISABLE KEYS */;
INSERT INTO `admin_class` VALUES ('CLS','SE',2025,'软件一班');
/*!40000 ALTER TABLE `admin_class` ENABLE KEYS */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `api_session` (
  `token_hash` binary(32) NOT NULL,
  `account_id` bigint unsigned NOT NULL,
  `expires_at` datetime(3) NOT NULL,
  PRIMARY KEY (`token_hash`),
  KEY `ix_session_expiry` (`expires_at`),
  KEY `account_id` (`account_id`),
  CONSTRAINT `api_session_ibfk_1` FOREIGN KEY (`account_id`) REFERENCES `user_account` (`account_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

/*!40000 ALTER TABLE `api_session` DISABLE KEYS */;
/*!40000 ALTER TABLE `api_session` ENABLE KEYS */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `approval_log` (
  `approval_id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `request_id` bigint unsigned NOT NULL,
  `actor_id` bigint unsigned NOT NULL,
  `action_type` enum('TAKE','APPROVE','REJECT','WITHDRAW') NOT NULL,
  `opinion` varchar(500) DEFAULT NULL,
  `acted_at` datetime(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  PRIMARY KEY (`approval_id`),
  KEY `ix_approval_request_time` (`request_id`,`acted_at`,`approval_id`),
  KEY `actor_id` (`actor_id`),
  CONSTRAINT `approval_log_ibfk_1` FOREIGN KEY (`request_id`) REFERENCES `request` (`request_id`),
  CONSTRAINT `approval_log_ibfk_2` FOREIGN KEY (`actor_id`) REFERENCES `user_account` (`account_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

/*!40000 ALTER TABLE `approval_log` DISABLE KEYS */;
/*!40000 ALTER TABLE `approval_log` ENABLE KEYS */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `campus` (
  `campus_code` varchar(10) NOT NULL,
  `campus_name` varchar(60) NOT NULL,
  PRIMARY KEY (`campus_code`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

/*!40000 ALTER TABLE `campus` DISABLE KEYS */;
INSERT INTO `campus` VALUES ('CP','样例校区'),('HAINAN','海南校区'),('MAIN','校本部'),('SHAHE','沙河校区');
/*!40000 ALTER TABLE `campus` ENABLE KEYS */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `classroom` (
  `room_code` varchar(24) NOT NULL,
  `campus_code` varchar(10) NOT NULL,
  `building` varchar(60) NOT NULL,
  `room_name` varchar(40) NOT NULL,
  `seat_count` smallint unsigned NOT NULL,
  `exam_capacity` smallint unsigned NOT NULL,
  `room_type` enum('GENERAL','MULTIMEDIA','LAB','SMART') NOT NULL DEFAULT 'MULTIMEDIA',
  `has_multimedia` tinyint(1) NOT NULL DEFAULT '1',
  `is_active` tinyint(1) NOT NULL DEFAULT '1',
  `source_system` varchar(32) NOT NULL,
  `synced_at` datetime(3) NOT NULL,
  PRIMARY KEY (`room_code`),
  KEY `campus_code` (`campus_code`),
  CONSTRAINT `classroom_ibfk_1` FOREIGN KEY (`campus_code`) REFERENCES `campus` (`campus_code`),
  CONSTRAINT `ck_classroom_multimedia_type` CHECK (((`room_type` not in (_utf8mb4'MULTIMEDIA',_utf8mb4'SMART')) or (`has_multimedia` = 1))),
  CONSTRAINT `classroom_chk_1` CHECK ((`has_multimedia` in (0,1))),
  CONSTRAINT `classroom_chk_2` CHECK ((`is_active` in (0,1))),
  CONSTRAINT `classroom_chk_3` CHECK (((`seat_count` > 0) and (`exam_capacity` <= `seat_count`)))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

/*!40000 ALTER TABLE `classroom` DISABLE KEYS */;
INSERT INTO `classroom` VALUES ('A101','CP','教学楼','A101',4,2,'MULTIMEDIA',1,1,'fixture','2026-09-01 00:00:00.000'),('A102','CP','教学楼','A102',4,3,'MULTIMEDIA',1,1,'fixture','2026-09-01 00:00:00.000'),('A103','CP','教学楼','A103',4,2,'MULTIMEDIA',1,1,'fixture','2026-09-01 00:00:00.000');
/*!40000 ALTER TABLE `classroom` ENABLE KEYS */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `correction_req` (
  `request_id` bigint unsigned NOT NULL,
  `grade_id` bigint unsigned NOT NULL,
  `review_request_id` bigint unsigned DEFAULT NULL,
  `expected_version` int unsigned NOT NULL,
  `old_snapshot` json NOT NULL,
  `proposed_snapshot` json NOT NULL,
  PRIMARY KEY (`request_id`),
  KEY `grade_id` (`grade_id`),
  KEY `review_request_id` (`review_request_id`),
  CONSTRAINT `correction_req_ibfk_1` FOREIGN KEY (`request_id`) REFERENCES `request` (`request_id`),
  CONSTRAINT `correction_req_ibfk_2` FOREIGN KEY (`grade_id`) REFERENCES `grade` (`grade_id`),
  CONSTRAINT `correction_req_ibfk_3` FOREIGN KEY (`review_request_id`) REFERENCES `review_req` (`request_id`),
  CONSTRAINT `correction_req_chk_1` CHECK ((`expected_version` > 0))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

/*!40000 ALTER TABLE `correction_req` DISABLE KEYS */;
/*!40000 ALTER TABLE `correction_req` ENABLE KEYS */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `course` (
  `course_code` varchar(20) NOT NULL,
  `course_name` varchar(120) NOT NULL,
  `department_code` varchar(10) NOT NULL,
  `credits` decimal(4,2) NOT NULL,
  `lecture_hours` smallint unsigned NOT NULL DEFAULT '0',
  `practice_hours` smallint unsigned NOT NULL DEFAULT '0',
  `seminar_hours` smallint unsigned NOT NULL DEFAULT '0',
  `lab_hours` smallint unsigned NOT NULL DEFAULT '0',
  `outside_hours` smallint unsigned NOT NULL DEFAULT '0',
  `assessment` enum('EXAM','ASSESSMENT') NOT NULL,
  `course_nature` varchar(40) NOT NULL,
  `is_active` tinyint(1) NOT NULL DEFAULT '1',
  PRIMARY KEY (`course_code`),
  KEY `department_code` (`department_code`),
  CONSTRAINT `course_ibfk_1` FOREIGN KEY (`department_code`) REFERENCES `department` (`department_code`),
  CONSTRAINT `course_chk_1` CHECK ((`credits` >= 0)),
  CONSTRAINT `course_chk_2` CHECK ((`is_active` in (0,1)))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

/*!40000 ALTER TABLE `course` DISABLE KEYS */;
INSERT INTO `course` VALUES ('DB25','数据库原理','CS',3.00,0,0,0,0,0,'EXAM','专业课',1),('DB26','数据库原理','CS',3.00,0,0,0,0,0,'EXAM','专业课',1),('LAB26','数据库实践','CS',1.00,0,0,0,0,0,'ASSESSMENT','专业课',1);
/*!40000 ALTER TABLE `course` ENABLE KEYS */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `deferral_req` (
  `enrollment_id` bigint unsigned NOT NULL,
  `exam_period` enum('BEGINNING','MIDTERM','FINAL') NOT NULL,
  `reason` varchar(500) NOT NULL,
  `evidence_ref` varchar(250) NOT NULL,
  `requested_at` datetime(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  `state` enum('PENDING','APPROVED','REJECTED') NOT NULL DEFAULT 'PENDING',
  `reviewed_by` bigint unsigned DEFAULT NULL,
  `reviewed_at` datetime(3) DEFAULT NULL,
  `review_opinion` varchar(500) DEFAULT NULL,
  PRIMARY KEY (`enrollment_id`,`exam_period`),
  KEY `ix_deferral_queue` (`state`,`requested_at`),
  KEY `reviewed_by` (`reviewed_by`),
  CONSTRAINT `deferral_req_ibfk_1` FOREIGN KEY (`enrollment_id`) REFERENCES `enrollment` (`enrollment_id`),
  CONSTRAINT `deferral_req_ibfk_2` FOREIGN KEY (`reviewed_by`) REFERENCES `user_account` (`account_id`),
  CONSTRAINT `ck_deferral_material` CHECK ((regexp_like(`reason`,_utf8mb4'[^[:space:]]') and regexp_like(`evidence_ref`,_utf8mb4'[^[:space:]]'))),
  CONSTRAINT `ck_deferral_review` CHECK ((((`state` = _utf8mb4'PENDING') and (`reviewed_by` is null) and (`reviewed_at` is null) and (`review_opinion` is null)) or ((`state` in (_utf8mb4'APPROVED',_utf8mb4'REJECTED')) and (`reviewed_by` is not null) and (`reviewed_at` is not null) and (`reviewed_at` >= `requested_at`))))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

/*!40000 ALTER TABLE `deferral_req` DISABLE KEYS */;
INSERT INTO `deferral_req` VALUES (1,'MIDTERM','样例原因','demo-proof','2026-11-01 00:00:00.000','PENDING',NULL,NULL,NULL),(1,'FINAL','样例原因','demo-proof','2026-12-01 12:30:00.000','APPROVED',1,'2026-12-21 08:59:59.999',NULL),(2,'MIDTERM','样例原因','demo-proof','2026-11-01 00:00:00.000','APPROVED',1,'2026-11-02 00:00:00.000',NULL),(3,'MIDTERM','样例原因','demo-proof','2026-11-01 00:00:00.000','REJECTED',1,'2026-11-02 00:00:00.000',NULL);
/*!40000 ALTER TABLE `deferral_req` ENABLE KEYS */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `department` (
  `department_code` varchar(10) NOT NULL,
  `department_name` varchar(100) NOT NULL,
  PRIMARY KEY (`department_code`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

/*!40000 ALTER TABLE `department` DISABLE KEYS */;
INSERT INTO `department` VALUES ('CS','计算机学院');
/*!40000 ALTER TABLE `department` ENABLE KEYS */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `enroll_log` (
  `log_id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `enrollment_id` bigint unsigned NOT NULL,
  `round_id` bigint unsigned NOT NULL,
  `actor_id` bigint unsigned NOT NULL,
  `old_state` enum('ENROLLED','DROPPED','COMPLETED') DEFAULT NULL,
  `new_state` enum('ENROLLED','DROPPED','COMPLETED') NOT NULL,
  `action_type` enum('SELECT','DROP','ADJUST','COMPLETE') NOT NULL,
  `reason` varchar(250) DEFAULT NULL,
  `acted_at` datetime(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  PRIMARY KEY (`log_id`),
  KEY `ix_enroll_log_time` (`enrollment_id`,`acted_at`,`log_id`),
  KEY `round_id` (`round_id`),
  KEY `actor_id` (`actor_id`),
  CONSTRAINT `enroll_log_ibfk_1` FOREIGN KEY (`enrollment_id`) REFERENCES `enrollment` (`enrollment_id`),
  CONSTRAINT `enroll_log_ibfk_2` FOREIGN KEY (`round_id`) REFERENCES `selection_round` (`round_id`),
  CONSTRAINT `enroll_log_ibfk_3` FOREIGN KEY (`actor_id`) REFERENCES `user_account` (`account_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

/*!40000 ALTER TABLE `enroll_log` DISABLE KEYS */;
/*!40000 ALTER TABLE `enroll_log` ENABLE KEYS */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `enrollment` (
  `enrollment_id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `section_id` bigint unsigned NOT NULL,
  `student_no` char(10) NOT NULL,
  `round_id` bigint unsigned NOT NULL,
  `study_type` enum('FIRST','RETAKE','MAKEUP_STUDY') NOT NULL DEFAULT 'FIRST',
  `is_exempt` tinyint(1) NOT NULL DEFAULT '0',
  `state` enum('ENROLLED','DROPPED','COMPLETED') NOT NULL,
  `selected_at` datetime(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  PRIMARY KEY (`enrollment_id`),
  UNIQUE KEY `uq_enroll_student_section` (`student_no`,`section_id`),
  KEY `ix_enroll_section_state_student` (`section_id`,`state`,`student_no`),
  KEY `ix_enroll_round_state` (`round_id`,`state`,`section_id`,`enrollment_id`),
  KEY `round_id` (`round_id`,`section_id`),
  CONSTRAINT `enrollment_ibfk_1` FOREIGN KEY (`student_no`) REFERENCES `student` (`student_no`),
  CONSTRAINT `enrollment_ibfk_2` FOREIGN KEY (`round_id`, `section_id`) REFERENCES `round_section` (`round_id`, `section_id`),
  CONSTRAINT `enrollment_chk_1` CHECK ((`is_exempt` in (0,1)))
) ENGINE=InnoDB AUTO_INCREMENT=8 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

/*!40000 ALTER TABLE `enrollment` DISABLE KEYS */;
INSERT INTO `enrollment` VALUES (1,1,'S1',1,'FIRST',0,'ENROLLED','2026-12-10 00:56:04.890'),(2,1,'S2',1,'FIRST',0,'ENROLLED','2026-12-10 00:56:04.890'),(3,2,'S3',1,'FIRST',0,'COMPLETED','2026-12-10 00:56:04.890'),(4,2,'S4',1,'FIRST',0,'ENROLLED','2026-12-10 00:56:04.890'),(5,3,'S5',1,'FIRST',0,'ENROLLED','2026-12-10 00:56:04.890'),(6,4,'S6',2,'FIRST',0,'COMPLETED','2026-12-10 00:56:04.890');
/*!40000 ALTER TABLE `enrollment` ENABLE KEYS */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `eval_answer` (
  `assignment_id` bigint unsigned NOT NULL,
  `indicator_id` bigint unsigned NOT NULL,
  `score` decimal(6,2) NOT NULL,
  PRIMARY KEY (`assignment_id`,`indicator_id`),
  KEY `indicator_id` (`indicator_id`),
  CONSTRAINT `eval_answer_ibfk_1` FOREIGN KEY (`assignment_id`) REFERENCES `evaluation` (`assignment_id`),
  CONSTRAINT `eval_answer_ibfk_2` FOREIGN KEY (`indicator_id`) REFERENCES `eval_indicator` (`indicator_id`),
  CONSTRAINT `eval_answer_chk_1` CHECK ((`score` >= 0))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

/*!40000 ALTER TABLE `eval_answer` DISABLE KEYS */;
/*!40000 ALTER TABLE `eval_answer` ENABLE KEYS */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `eval_assignment` (
  `assignment_id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `target_id` bigint unsigned NOT NULL,
  `enrollment_id` bigint unsigned NOT NULL,
  PRIMARY KEY (`assignment_id`),
  UNIQUE KEY `uq_eval_assignment` (`target_id`,`enrollment_id`),
  KEY `ix_eval_assignment_enrollment` (`enrollment_id`,`target_id`),
  CONSTRAINT `eval_assignment_ibfk_1` FOREIGN KEY (`target_id`) REFERENCES `eval_target` (`target_id`),
  CONSTRAINT `eval_assignment_ibfk_2` FOREIGN KEY (`enrollment_id`) REFERENCES `enrollment` (`enrollment_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

/*!40000 ALTER TABLE `eval_assignment` DISABLE KEYS */;
/*!40000 ALTER TABLE `eval_assignment` ENABLE KEYS */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `eval_batch` (
  `batch_id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `term_code` char(11) NOT NULL,
  `scheme_id` bigint unsigned NOT NULL,
  `batch_name` varchar(80) NOT NULL,
  `category` varchar(24) NOT NULL,
  `opens_at` datetime(3) NOT NULL,
  `closes_at` datetime(3) NOT NULL,
  `state` enum('DRAFT','OPEN','CLOSED','AGGREGATED') NOT NULL DEFAULT 'DRAFT',
  PRIMARY KEY (`batch_id`),
  UNIQUE KEY `uq_eval_batch_name` (`term_code`,`batch_name`),
  KEY `scheme_id` (`scheme_id`),
  CONSTRAINT `eval_batch_ibfk_1` FOREIGN KEY (`term_code`) REFERENCES `term` (`term_code`),
  CONSTRAINT `eval_batch_ibfk_2` FOREIGN KEY (`scheme_id`) REFERENCES `eval_scheme` (`scheme_id`),
  CONSTRAINT `eval_batch_chk_1` CHECK ((`closes_at` > `opens_at`))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

/*!40000 ALTER TABLE `eval_batch` DISABLE KEYS */;
/*!40000 ALTER TABLE `eval_batch` ENABLE KEYS */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `eval_indicator` (
  `indicator_id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `scheme_id` bigint unsigned NOT NULL,
  `indicator_text` varchar(250) NOT NULL,
  `weight_percent` decimal(5,2) NOT NULL,
  `max_score` decimal(6,2) NOT NULL,
  `order_no` smallint unsigned NOT NULL,
  PRIMARY KEY (`indicator_id`),
  UNIQUE KEY `uq_eval_indicator_order` (`scheme_id`,`order_no`),
  CONSTRAINT `eval_indicator_ibfk_1` FOREIGN KEY (`scheme_id`) REFERENCES `eval_scheme` (`scheme_id`),
  CONSTRAINT `eval_indicator_chk_1` CHECK (((`weight_percent` > 0) and (`weight_percent` <= 100))),
  CONSTRAINT `eval_indicator_chk_2` CHECK ((`max_score` > 0))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

/*!40000 ALTER TABLE `eval_indicator` DISABLE KEYS */;
/*!40000 ALTER TABLE `eval_indicator` ENABLE KEYS */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `eval_indicator_result` (
  `target_id` bigint unsigned NOT NULL,
  `indicator_id` bigint unsigned NOT NULL,
  `average_score` decimal(6,2) NOT NULL,
  PRIMARY KEY (`target_id`,`indicator_id`),
  KEY `indicator_id` (`indicator_id`),
  CONSTRAINT `eval_indicator_result_ibfk_1` FOREIGN KEY (`target_id`) REFERENCES `eval_result` (`target_id`),
  CONSTRAINT `eval_indicator_result_ibfk_2` FOREIGN KEY (`indicator_id`) REFERENCES `eval_indicator` (`indicator_id`),
  CONSTRAINT `eval_indicator_result_chk_1` CHECK ((`average_score` >= 0))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

/*!40000 ALTER TABLE `eval_indicator_result` DISABLE KEYS */;
/*!40000 ALTER TABLE `eval_indicator_result` ENABLE KEYS */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `eval_result` (
  `target_id` bigint unsigned NOT NULL,
  `eligible_count` int unsigned NOT NULL,
  `response_count` int unsigned NOT NULL,
  `average_score` decimal(5,2) DEFAULT NULL,
  `aggregated_at` datetime(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  PRIMARY KEY (`target_id`),
  CONSTRAINT `eval_result_ibfk_1` FOREIGN KEY (`target_id`) REFERENCES `eval_target` (`target_id`),
  CONSTRAINT `eval_result_chk_1` CHECK ((`average_score` between 0 and 100)),
  CONSTRAINT `eval_result_chk_2` CHECK ((`response_count` <= `eligible_count`)),
  CONSTRAINT `eval_result_chk_3` CHECK ((((`response_count` = 0) and (`average_score` is null)) or ((`response_count` > 0) and (`average_score` is not null))))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

/*!40000 ALTER TABLE `eval_result` DISABLE KEYS */;
/*!40000 ALTER TABLE `eval_result` ENABLE KEYS */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `eval_scheme` (
  `scheme_id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `scheme_code` varchar(24) NOT NULL,
  `version_no` smallint unsigned NOT NULL,
  `scheme_name` varchar(80) NOT NULL,
  PRIMARY KEY (`scheme_id`),
  UNIQUE KEY `uq_eval_scheme_version` (`scheme_code`,`version_no`),
  CONSTRAINT `eval_scheme_chk_1` CHECK ((`version_no` > 0))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

/*!40000 ALTER TABLE `eval_scheme` DISABLE KEYS */;
/*!40000 ALTER TABLE `eval_scheme` ENABLE KEYS */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `eval_target` (
  `target_id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `batch_id` bigint unsigned NOT NULL,
  `section_id` bigint unsigned NOT NULL,
  `teacher_no` varchar(20) NOT NULL,
  PRIMARY KEY (`target_id`),
  UNIQUE KEY `uq_eval_target` (`batch_id`,`section_id`,`teacher_no`),
  KEY `ix_eval_target_teacher` (`teacher_no`,`batch_id`,`target_id`),
  KEY `section_id` (`section_id`,`teacher_no`),
  CONSTRAINT `eval_target_ibfk_1` FOREIGN KEY (`batch_id`) REFERENCES `eval_batch` (`batch_id`),
  CONSTRAINT `eval_target_ibfk_2` FOREIGN KEY (`section_id`, `teacher_no`) REFERENCES `section_teacher` (`section_id`, `teacher_no`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

/*!40000 ALTER TABLE `eval_target` DISABLE KEYS */;
/*!40000 ALTER TABLE `eval_target` ENABLE KEYS */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `evaluation` (
  `assignment_id` bigint unsigned NOT NULL,
  `total_score` decimal(5,2) NOT NULL,
  `comment_text` varchar(1000) DEFAULT NULL,
  `submitted_at` datetime(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  PRIMARY KEY (`assignment_id`),
  CONSTRAINT `evaluation_ibfk_1` FOREIGN KEY (`assignment_id`) REFERENCES `eval_assignment` (`assignment_id`),
  CONSTRAINT `evaluation_chk_1` CHECK ((`total_score` between 0 and 100))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

/*!40000 ALTER TABLE `evaluation` DISABLE KEYS */;
/*!40000 ALTER TABLE `evaluation` ENABLE KEYS */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `exam` (
  `exam_id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `exam_period` enum('BEGINNING','MIDTERM','FINAL') NOT NULL,
  `attempt_kind` enum('REGULAR','FOLLOW_UP') NOT NULL,
  `starts_at` datetime(3) NOT NULL,
  `ends_at` datetime(3) NOT NULL,
  `state` enum('DRAFT','PUBLISHED','CANCELLED') NOT NULL DEFAULT 'DRAFT',
  PRIMARY KEY (`exam_id`),
  CONSTRAINT `ck_exam_time_order` CHECK ((`ends_at` > `starts_at`))
) ENGINE=InnoDB AUTO_INCREMENT=105 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

/*!40000 ALTER TABLE `exam` DISABLE KEYS */;
INSERT INTO `exam` VALUES (4,'FINAL','REGULAR','2026-12-21 09:00:00.000','2026-12-21 11:00:00.000','PUBLISHED'),(101,'MIDTERM','REGULAR','2026-11-04 09:00:00.000','2026-11-04 11:00:00.000','PUBLISHED'),(102,'FINAL','FOLLOW_UP','2027-03-02 09:00:00.000','2027-03-02 11:00:00.000','PUBLISHED'),(103,'MIDTERM','FOLLOW_UP','2026-11-11 09:00:00.000','2026-11-11 11:00:00.000','PUBLISHED');
/*!40000 ALTER TABLE `exam` ENABLE KEYS */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `exam_candidate` (
  `exam_id` bigint unsigned NOT NULL,
  `enrollment_id` bigint unsigned NOT NULL,
  `room_code` varchar(24) NOT NULL,
  PRIMARY KEY (`exam_id`,`enrollment_id`),
  KEY `ix_exam_candidate_enrollment` (`enrollment_id`),
  KEY `ix_exam_candidate_room` (`room_code`,`exam_id`),
  CONSTRAINT `exam_candidate_ibfk_1` FOREIGN KEY (`exam_id`) REFERENCES `exam` (`exam_id`),
  CONSTRAINT `exam_candidate_ibfk_2` FOREIGN KEY (`enrollment_id`) REFERENCES `enrollment` (`enrollment_id`),
  CONSTRAINT `exam_candidate_ibfk_3` FOREIGN KEY (`room_code`) REFERENCES `classroom` (`room_code`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

/*!40000 ALTER TABLE `exam_candidate` DISABLE KEYS */;
INSERT INTO `exam_candidate` VALUES (4,1,'A101'),(4,2,'A101'),(101,1,'A101'),(101,2,'A101'),(4,3,'A102'),(4,4,'A102'),(101,3,'A102'),(102,1,'A102'),(102,2,'A102'),(102,3,'A102'),(103,2,'A102');
/*!40000 ALTER TABLE `exam_candidate` ENABLE KEYS */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `exempt_req` (
  `request_id` bigint unsigned NOT NULL,
  `enrollment_id` bigint unsigned NOT NULL,
  PRIMARY KEY (`request_id`),
  KEY `enrollment_id` (`enrollment_id`),
  CONSTRAINT `exempt_req_ibfk_1` FOREIGN KEY (`request_id`) REFERENCES `request` (`request_id`),
  CONSTRAINT `exempt_req_ibfk_2` FOREIGN KEY (`enrollment_id`) REFERENCES `enrollment` (`enrollment_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

/*!40000 ALTER TABLE `exempt_req` DISABLE KEYS */;
/*!40000 ALTER TABLE `exempt_req` ENABLE KEYS */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `family_member` (
  `student_no` char(10) NOT NULL,
  `member_no` smallint unsigned NOT NULL,
  `member_name` varchar(50) NOT NULL,
  `relationship_name` varchar(24) NOT NULL,
  `id_document_type` varchar(16) DEFAULT NULL,
  `id_document_cipher` varbinary(512) DEFAULT NULL,
  `phone_cipher` varbinary(512) DEFAULT NULL,
  `is_employed` tinyint(1) DEFAULT NULL,
  PRIMARY KEY (`student_no`,`member_no`),
  CONSTRAINT `family_member_ibfk_1` FOREIGN KEY (`student_no`) REFERENCES `student` (`student_no`),
  CONSTRAINT `family_member_chk_1` CHECK ((`is_employed` in (0,1)))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

/*!40000 ALTER TABLE `family_member` DISABLE KEYS */;
/*!40000 ALTER TABLE `family_member` ENABLE KEYS */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `gpa_rule` (
  `rule_id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `scale_id` bigint unsigned NOT NULL,
  `min_score` decimal(5,2) DEFAULT NULL,
  `max_score` decimal(5,2) DEFAULT NULL,
  `level_code` varchar(12) DEFAULT NULL,
  `comparable_score` decimal(5,2) DEFAULT NULL,
  `gpa` decimal(3,2) NOT NULL,
  `passed` tinyint(1) NOT NULL,
  PRIMARY KEY (`rule_id`),
  UNIQUE KEY `uq_gpa_rule_level` (`scale_id`,`level_code`),
  UNIQUE KEY `uq_gpa_rule_range_start` (`scale_id`,`min_score`),
  CONSTRAINT `gpa_rule_ibfk_1` FOREIGN KEY (`scale_id`) REFERENCES `grade_scale` (`scale_id`),
  CONSTRAINT `gpa_rule_chk_1` CHECK ((`gpa` between 0 and 4)),
  CONSTRAINT `gpa_rule_chk_2` CHECK ((`passed` in (0,1))),
  CONSTRAINT `gpa_rule_chk_3` CHECK ((((`level_code` is not null) and (`min_score` is null) and (`max_score` is null) and (`comparable_score` is not null) and (`comparable_score` between 0 and 100)) or ((`level_code` is null) and (`min_score` is not null) and (`max_score` is not null) and (`min_score` between 0 and 100) and (`max_score` between `min_score` and 100) and (`comparable_score` is null))))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

/*!40000 ALTER TABLE `gpa_rule` DISABLE KEYS */;
/*!40000 ALTER TABLE `gpa_rule` ENABLE KEYS */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `grade` (
  `grade_id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `sheet_id` bigint unsigned NOT NULL,
  `enrollment_id` bigint unsigned NOT NULL,
  `total_score` decimal(5,2) DEFAULT NULL,
  `level_code` varchar(12) DEFAULT NULL,
  `grade_flag` enum('NORMAL','ABSENT','DEFERRED','VIOLATION','CHEATING','INELIGIBLE') NOT NULL DEFAULT 'NORMAL',
  `rule_id` bigint unsigned DEFAULT NULL,
  `gpa_snapshot` decimal(3,2) DEFAULT NULL,
  `credits_snapshot` decimal(4,2) NOT NULL,
  `hours_snapshot` int unsigned NOT NULL,
  `nature_snapshot` varchar(40) NOT NULL,
  `version_no` int unsigned NOT NULL DEFAULT '1',
  PRIMARY KEY (`grade_id`),
  UNIQUE KEY `uq_grade_sheet_enrollment` (`sheet_id`,`enrollment_id`),
  KEY `ix_grade_enroll_history` (`enrollment_id`,`sheet_id`),
  KEY `rule_id` (`rule_id`),
  CONSTRAINT `grade_ibfk_1` FOREIGN KEY (`sheet_id`) REFERENCES `grade_sheet` (`sheet_id`),
  CONSTRAINT `grade_ibfk_2` FOREIGN KEY (`enrollment_id`) REFERENCES `enrollment` (`enrollment_id`),
  CONSTRAINT `grade_ibfk_3` FOREIGN KEY (`rule_id`) REFERENCES `gpa_rule` (`rule_id`),
  CONSTRAINT `grade_chk_1` CHECK ((`total_score` between 0 and 100)),
  CONSTRAINT `grade_chk_2` CHECK ((`gpa_snapshot` between 0 and 4)),
  CONSTRAINT `grade_chk_3` CHECK ((`credits_snapshot` >= 0)),
  CONSTRAINT `grade_chk_4` CHECK ((`version_no` > 0)),
  CONSTRAINT `grade_chk_5` CHECK (((`total_score` is null) or (`level_code` is null))),
  CONSTRAINT `grade_chk_6` CHECK ((((`rule_id` is null) and (`gpa_snapshot` is null)) or ((`rule_id` is not null) and (`gpa_snapshot` is not null)))),
  CONSTRAINT `grade_chk_7` CHECK (((`grade_flag` = _utf8mb4'NORMAL') or ((`total_score` is null) and (`level_code` is null) and (`rule_id` is null))))
) ENGINE=InnoDB AUTO_INCREMENT=11 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

/*!40000 ALTER TABLE `grade` DISABLE KEYS */;
INSERT INTO `grade` VALUES (1,1,1,NULL,NULL,'DEFERRED',NULL,NULL,3.00,48,'专业课',1),(2,1,2,85.00,NULL,'NORMAL',NULL,NULL,3.00,48,'专业课',1),(3,1,3,85.00,NULL,'NORMAL',NULL,NULL,3.00,48,'专业课',1),(4,3,1,55.00,NULL,'NORMAL',NULL,NULL,3.00,48,'专业课',1),(5,3,2,75.00,NULL,'NORMAL',NULL,NULL,3.00,48,'专业课',1),(6,3,3,75.00,NULL,'NORMAL',NULL,NULL,3.00,48,'专业课',1),(7,2,1,0.00,NULL,'NORMAL',NULL,NULL,3.00,48,'专业课',1),(8,2,3,100.00,NULL,'NORMAL',NULL,NULL,3.00,48,'专业课',1),(9,2,2,99.00,NULL,'NORMAL',NULL,NULL,3.00,48,'专业课',1),(10,1,4,NULL,NULL,'ABSENT',NULL,NULL,3.00,48,'专业课',1);
/*!40000 ALTER TABLE `grade` ENABLE KEYS */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `grade_component` (
  `component_id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `sheet_id` bigint unsigned NOT NULL,
  `component_name` varchar(40) NOT NULL,
  `weight_percent` decimal(5,2) NOT NULL,
  `order_no` smallint unsigned NOT NULL,
  PRIMARY KEY (`component_id`),
  UNIQUE KEY `uq_component_name` (`sheet_id`,`component_name`),
  UNIQUE KEY `uq_component_order` (`sheet_id`,`order_no`),
  CONSTRAINT `grade_component_ibfk_1` FOREIGN KEY (`sheet_id`) REFERENCES `grade_sheet` (`sheet_id`),
  CONSTRAINT `grade_component_chk_1` CHECK (((`weight_percent` > 0) and (`weight_percent` <= 100)))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

/*!40000 ALTER TABLE `grade_component` DISABLE KEYS */;
/*!40000 ALTER TABLE `grade_component` ENABLE KEYS */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `grade_input_window` (
  `window_id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `term_code` char(11) NOT NULL,
  `attempt_kind` enum('REGULAR','FOLLOW_UP') NOT NULL,
  `opens_at` datetime(3) NOT NULL,
  `closes_at` datetime(3) NOT NULL,
  PRIMARY KEY (`window_id`),
  UNIQUE KEY `uq_grade_window` (`term_code`,`attempt_kind`),
  CONSTRAINT `grade_input_window_ibfk_1` FOREIGN KEY (`term_code`) REFERENCES `term` (`term_code`),
  CONSTRAINT `grade_input_window_chk_1` CHECK ((`closes_at` > `opens_at`))
) ENGINE=InnoDB AUTO_INCREMENT=3 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

/*!40000 ALTER TABLE `grade_input_window` DISABLE KEYS */;
INSERT INTO `grade_input_window` VALUES (1,'2026-2027-1','REGULAR','2026-12-22 00:00:00.000','2027-01-30 00:00:00.000'),(2,'2026-2027-1','FOLLOW_UP','2027-03-02 11:30:00.000','2027-03-12 18:00:00.000');
/*!40000 ALTER TABLE `grade_input_window` ENABLE KEYS */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `grade_item` (
  `grade_id` bigint unsigned NOT NULL,
  `component_id` bigint unsigned NOT NULL,
  `item_score` decimal(5,2) NOT NULL,
  PRIMARY KEY (`grade_id`,`component_id`),
  KEY `component_id` (`component_id`),
  CONSTRAINT `grade_item_ibfk_1` FOREIGN KEY (`grade_id`) REFERENCES `grade` (`grade_id`),
  CONSTRAINT `grade_item_ibfk_2` FOREIGN KEY (`component_id`) REFERENCES `grade_component` (`component_id`),
  CONSTRAINT `grade_item_chk_1` CHECK ((`item_score` between 0 and 100))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

/*!40000 ALTER TABLE `grade_item` DISABLE KEYS */;
/*!40000 ALTER TABLE `grade_item` ENABLE KEYS */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `grade_log` (
  `log_id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `grade_id` bigint unsigned NOT NULL,
  `correction_request_id` bigint unsigned NOT NULL,
  `actor_id` bigint unsigned NOT NULL,
  `old_version` int unsigned NOT NULL,
  `new_version` int unsigned NOT NULL,
  `old_snapshot` json NOT NULL,
  `new_snapshot` json NOT NULL,
  `acted_at` datetime(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  PRIMARY KEY (`log_id`),
  UNIQUE KEY `uq_grade_log_correction` (`correction_request_id`),
  UNIQUE KEY `uq_grade_log_version` (`grade_id`,`new_version`),
  KEY `actor_id` (`actor_id`),
  CONSTRAINT `grade_log_ibfk_1` FOREIGN KEY (`grade_id`) REFERENCES `grade` (`grade_id`),
  CONSTRAINT `grade_log_ibfk_2` FOREIGN KEY (`correction_request_id`) REFERENCES `correction_req` (`request_id`),
  CONSTRAINT `grade_log_ibfk_3` FOREIGN KEY (`actor_id`) REFERENCES `user_account` (`account_id`),
  CONSTRAINT `grade_log_chk_1` CHECK ((`new_version` = (`old_version` + 1)))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

/*!40000 ALTER TABLE `grade_log` DISABLE KEYS */;
/*!40000 ALTER TABLE `grade_log` ENABLE KEYS */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `grade_scale` (
  `scale_id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `scale_code` varchar(20) NOT NULL,
  `version_no` smallint unsigned NOT NULL,
  `scale_name` varchar(60) NOT NULL,
  `value_kind` enum('NUMERIC','LEVEL') NOT NULL,
  `state` enum('DRAFT','PUBLISHED','RETIRED') NOT NULL DEFAULT 'DRAFT',
  PRIMARY KEY (`scale_id`),
  UNIQUE KEY `uq_grade_scale_version` (`scale_code`,`version_no`),
  CONSTRAINT `grade_scale_chk_1` CHECK ((`version_no` > 0))
) ENGINE=InnoDB AUTO_INCREMENT=2 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

/*!40000 ALTER TABLE `grade_scale` DISABLE KEYS */;
INSERT INTO `grade_scale` VALUES (1,'NUM',1,'百分制','NUMERIC','PUBLISHED');
/*!40000 ALTER TABLE `grade_scale` ENABLE KEYS */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `grade_sheet` (
  `sheet_id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `section_id` bigint unsigned DEFAULT NULL,
  `window_id` bigint unsigned NOT NULL,
  `exam_id` bigint unsigned DEFAULT NULL,
  `attempt_no` tinyint unsigned NOT NULL DEFAULT '1',
  `scale_id` bigint unsigned DEFAULT NULL,
  `state` enum('EMPTY','DRAFT','SUBMITTED','PUBLISHED') NOT NULL DEFAULT 'EMPTY',
  `submitted_at` datetime(3) DEFAULT NULL,
  `published_at` datetime(3) DEFAULT NULL,
  PRIMARY KEY (`sheet_id`),
  UNIQUE KEY `uq_grade_sheet_window` (`section_id`,`window_id`,`attempt_no`),
  UNIQUE KEY `uq_grade_sheet_exam` (`exam_id`),
  KEY `ix_grade_sheet_review` (`state`,`submitted_at`,`sheet_id`),
  KEY `window_id` (`window_id`),
  KEY `scale_id` (`scale_id`),
  CONSTRAINT `grade_sheet_ibfk_1` FOREIGN KEY (`section_id`) REFERENCES `section` (`section_id`),
  CONSTRAINT `grade_sheet_ibfk_2` FOREIGN KEY (`window_id`) REFERENCES `grade_input_window` (`window_id`),
  CONSTRAINT `grade_sheet_ibfk_3` FOREIGN KEY (`exam_id`) REFERENCES `exam` (`exam_id`),
  CONSTRAINT `grade_sheet_ibfk_4` FOREIGN KEY (`scale_id`) REFERENCES `grade_scale` (`scale_id`),
  CONSTRAINT `ck_grade_sheet_source` CHECK (((`exam_id` is null) <> (`section_id` is null))),
  CONSTRAINT `grade_sheet_chk_1` CHECK ((`attempt_no` > 0)),
  CONSTRAINT `grade_sheet_chk_2` CHECK ((((`state` in (_utf8mb4'SUBMITTED',_utf8mb4'PUBLISHED')) and (`scale_id` is not null) and (`submitted_at` is not null)) or ((`state` in (_utf8mb4'EMPTY',_utf8mb4'DRAFT')) and (`submitted_at` is null)))),
  CONSTRAINT `grade_sheet_chk_3` CHECK ((((`state` = _utf8mb4'PUBLISHED') and (`published_at` is not null) and (`published_at` >= `submitted_at`)) or ((`state` <> _utf8mb4'PUBLISHED') and (`published_at` is null))))
) ENGINE=InnoDB AUTO_INCREMENT=4 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

/*!40000 ALTER TABLE `grade_sheet` DISABLE KEYS */;
INSERT INTO `grade_sheet` VALUES (1,NULL,1,4,1,1,'PUBLISHED','2026-12-22 09:00:00.000','2026-12-22 10:00:00.000'),(2,NULL,1,101,1,1,'DRAFT',NULL,NULL),(3,NULL,2,102,1,1,'PUBLISHED','2027-03-03 09:00:00.000','2027-03-03 10:00:00.000');
/*!40000 ALTER TABLE `grade_sheet` ENABLE KEYS */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `grade_sheet_log` (
  `log_id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `sheet_id` bigint unsigned NOT NULL,
  `actor_id` bigint unsigned NOT NULL,
  `action_type` enum('SUBMIT','RETURN','PUBLISH') NOT NULL,
  `opinion` varchar(500) DEFAULT NULL,
  `acted_at` datetime(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  PRIMARY KEY (`log_id`),
  KEY `ix_grade_sheet_log_time` (`sheet_id`,`acted_at`,`log_id`),
  KEY `actor_id` (`actor_id`),
  CONSTRAINT `grade_sheet_log_ibfk_1` FOREIGN KEY (`sheet_id`) REFERENCES `grade_sheet` (`sheet_id`),
  CONSTRAINT `grade_sheet_log_ibfk_2` FOREIGN KEY (`actor_id`) REFERENCES `user_account` (`account_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

/*!40000 ALTER TABLE `grade_sheet_log` DISABLE KEYS */;
/*!40000 ALTER TABLE `grade_sheet_log` ENABLE KEYS */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `import_batch` (
  `batch_id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `source_system` varchar(32) NOT NULL,
  `source_batch_no` varchar(64) NOT NULL,
  `content_sha256` binary(32) NOT NULL,
  `created_at` datetime(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  `state` enum('PENDING','IMPORTED','FAILED') NOT NULL DEFAULT 'PENDING',
  PRIMARY KEY (`batch_id`),
  UNIQUE KEY `uq_import_source` (`source_system`,`source_batch_no`)
) ENGINE=InnoDB AUTO_INCREMENT=2 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

/*!40000 ALTER TABLE `import_batch` DISABLE KEYS */;
INSERT INTO `import_batch` VALUES (1,'fixture','EXAM1',0x513DE5B638A39D20E2E0660E6BAFCA064A9FCDF5963AF776C607152C306E0C0F,'2026-12-10 00:56:04.870','PENDING');
/*!40000 ALTER TABLE `import_batch` ENABLE KEYS */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `info_change_item` (
  `request_id` bigint unsigned NOT NULL,
  `field_code` enum('PHONE','EMAIL','ADDRESS','NAME_PINYIN') NOT NULL,
  `old_value_cipher` varbinary(2048) DEFAULT NULL,
  `new_value_cipher` varbinary(2048) DEFAULT NULL,
  PRIMARY KEY (`request_id`,`field_code`),
  CONSTRAINT `info_change_item_ibfk_1` FOREIGN KEY (`request_id`) REFERENCES `request` (`request_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

/*!40000 ALTER TABLE `info_change_item` DISABLE KEYS */;
/*!40000 ALTER TABLE `info_change_item` ENABLE KEYS */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `invigilation` (
  `exam_id` bigint unsigned NOT NULL,
  `teacher_no` varchar(20) NOT NULL,
  `room_code` varchar(24) NOT NULL,
  PRIMARY KEY (`exam_id`,`teacher_no`),
  KEY `ix_invigilation_teacher` (`teacher_no`,`exam_id`),
  KEY `ix_invigilation_room` (`room_code`),
  CONSTRAINT `invigilation_ibfk_1` FOREIGN KEY (`exam_id`) REFERENCES `exam` (`exam_id`),
  CONSTRAINT `invigilation_ibfk_2` FOREIGN KEY (`teacher_no`) REFERENCES `teacher` (`teacher_no`),
  CONSTRAINT `invigilation_ibfk_3` FOREIGN KEY (`room_code`) REFERENCES `classroom` (`room_code`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

/*!40000 ALTER TABLE `invigilation` DISABLE KEYS */;
INSERT INTO `invigilation` VALUES (4,'T-A','A101'),(4,'T-C','A101'),(101,'T-C','A101'),(4,'T-B','A102'),(101,'T-B','A102'),(102,'T-C','A102'),(103,'T-C','A102');
/*!40000 ALTER TABLE `invigilation` ENABLE KEYS */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `major` (
  `major_code` varchar(16) NOT NULL,
  `department_code` varchar(10) NOT NULL,
  `major_name` varchar(100) NOT NULL,
  `national_code` varchar(16) DEFAULT NULL,
  `national_name` varchar(100) DEFAULT NULL,
  `study_years` tinyint unsigned NOT NULL,
  PRIMARY KEY (`major_code`),
  KEY `department_code` (`department_code`),
  CONSTRAINT `major_ibfk_1` FOREIGN KEY (`department_code`) REFERENCES `department` (`department_code`),
  CONSTRAINT `major_chk_1` CHECK ((`study_years` > 0))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

/*!40000 ALTER TABLE `major` DISABLE KEYS */;
INSERT INTO `major` VALUES ('SE','CS','软件工程',NULL,NULL,4);
/*!40000 ALTER TABLE `major` ENABLE KEYS */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `operation_log` (
  `log_id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `actor_id` bigint unsigned NOT NULL,
  `action_code` varchar(48) NOT NULL,
  `target_kind` varchar(32) NOT NULL,
  `target_ref` varchar(96) NOT NULL,
  `result_code` varchar(24) NOT NULL,
  `acted_at` datetime(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  PRIMARY KEY (`log_id`),
  KEY `ix_operation_actor_time` (`actor_id`,`acted_at`),
  KEY `ix_operation_action_time` (`action_code`,`acted_at`),
  CONSTRAINT `operation_log_ibfk_1` FOREIGN KEY (`actor_id`) REFERENCES `user_account` (`account_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

/*!40000 ALTER TABLE `operation_log` DISABLE KEYS */;
/*!40000 ALTER TABLE `operation_log` ENABLE KEYS */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `period_time` (
  `campus_code` varchar(10) NOT NULL,
  `period_no` tinyint unsigned NOT NULL,
  `starts_at` time NOT NULL,
  `ends_at` time NOT NULL,
  PRIMARY KEY (`campus_code`,`period_no`),
  CONSTRAINT `period_time_ibfk_1` FOREIGN KEY (`campus_code`) REFERENCES `campus` (`campus_code`),
  CONSTRAINT `period_time_chk_1` CHECK ((`period_no` between 1 and 14)),
  CONSTRAINT `period_time_chk_2` CHECK (((`starts_at` >= _utf8mb4'00:00:00') and (`ends_at` < _utf8mb4'24:00:00') and (`ends_at` > `starts_at`)))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

/*!40000 ALTER TABLE `period_time` DISABLE KEYS */;
INSERT INTO `period_time` VALUES ('CP',1,'09:00:00','09:45:00'),('CP',2,'09:50:00','10:35:00'),('HAINAN',1,'08:00:00','08:45:00'),('HAINAN',2,'08:50:00','09:35:00'),('HAINAN',3,'09:50:00','10:35:00'),('HAINAN',4,'10:40:00','11:25:00'),('HAINAN',5,'14:00:00','14:45:00'),('HAINAN',6,'14:50:00','15:35:00'),('HAINAN',7,'15:50:00','16:35:00'),('HAINAN',8,'16:40:00','17:25:00'),('HAINAN',9,'19:30:00','20:15:00'),('HAINAN',10,'20:20:00','21:05:00'),('HAINAN',11,'21:10:00','21:55:00'),('MAIN',1,'08:00:00','08:45:00'),('MAIN',2,'08:50:00','09:35:00'),('MAIN',3,'09:50:00','10:35:00'),('MAIN',4,'10:40:00','11:25:00'),('MAIN',5,'11:30:00','12:15:00'),('MAIN',6,'13:00:00','13:45:00'),('MAIN',7,'13:50:00','14:35:00'),('MAIN',8,'14:45:00','15:30:00'),('MAIN',9,'15:40:00','16:25:00'),('MAIN',10,'16:35:00','17:20:00'),('MAIN',11,'17:25:00','18:10:00'),('MAIN',12,'18:30:00','19:15:00'),('MAIN',13,'19:20:00','20:05:00'),('MAIN',14,'20:10:00','20:55:00'),('SHAHE',1,'08:00:00','08:45:00'),('SHAHE',2,'08:50:00','09:35:00'),('SHAHE',3,'09:50:00','10:35:00'),('SHAHE',4,'10:40:00','11:25:00'),('SHAHE',5,'11:30:00','12:15:00'),('SHAHE',6,'13:00:00','13:45:00'),('SHAHE',7,'13:50:00','14:35:00'),('SHAHE',8,'14:45:00','15:30:00'),('SHAHE',9,'15:40:00','16:25:00'),('SHAHE',10,'16:35:00','17:20:00'),('SHAHE',11,'17:25:00','18:10:00'),('SHAHE',12,'18:30:00','19:15:00'),('SHAHE',13,'19:20:00','20:05:00'),('SHAHE',14,'20:10:00','20:55:00');
/*!40000 ALTER TABLE `period_time` ENABLE KEYS */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `permission` (
  `permission_code` varchar(64) NOT NULL,
  `permission_name` varchar(80) NOT NULL,
  PRIMARY KEY (`permission_code`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

/*!40000 ALTER TABLE `permission` DISABLE KEYS */;
INSERT INTO `permission` VALUES ('roster.own','查看本人授课名单'),('schedule.manage','排课与调课'),('selection.manage','管理选课轮次'),('selection.self','本人选退课');
/*!40000 ALTER TABLE `permission` ENABLE KEYS */;
SET @saved_cs_client     = @@character_set_client;
/*!50503 SET character_set_client = utf8mb4 */;
/*!50001 CREATE VIEW `preflight_enrollment_result` AS SELECT
 1 AS `enrollment_id`,
 1 AS `student_no`,
 1 AS `enrollment_state`,
 1 AS `course_code`,
 1 AS `origin_term`,
 1 AS `assessment`,
 1 AS `teaching_teacher`*/;
SET character_set_client = @saved_cs_client;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `program` (
  `program_id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `major_code` varchar(16) NOT NULL,
  `entry_year` smallint unsigned NOT NULL,
  `required_credits` decimal(6,2) NOT NULL,
  PRIMARY KEY (`program_id`),
  UNIQUE KEY `uq_program_cohort` (`major_code`,`entry_year`),
  CONSTRAINT `program_ibfk_1` FOREIGN KEY (`major_code`) REFERENCES `major` (`major_code`),
  CONSTRAINT `program_chk_1` CHECK ((`required_credits` > 0))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

/*!40000 ALTER TABLE `program` DISABLE KEYS */;
/*!40000 ALTER TABLE `program` ENABLE KEYS */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `program_course` (
  `program_id` bigint unsigned NOT NULL,
  `course_code` varchar(20) NOT NULL,
  `curriculum_group` varchar(40) NOT NULL,
  `course_attribute` enum('REQUIRED','ELECTIVE','FREE_ELECTIVE') NOT NULL,
  `suggested_term` tinyint unsigned NOT NULL,
  PRIMARY KEY (`program_id`,`course_code`),
  KEY `course_code` (`course_code`),
  CONSTRAINT `program_course_ibfk_1` FOREIGN KEY (`program_id`) REFERENCES `program` (`program_id`),
  CONSTRAINT `program_course_ibfk_2` FOREIGN KEY (`course_code`) REFERENCES `course` (`course_code`),
  CONSTRAINT `program_course_chk_1` CHECK ((`suggested_term` > 0))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

/*!40000 ALTER TABLE `program_course` DISABLE KEYS */;
/*!40000 ALTER TABLE `program_course` ENABLE KEYS */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `request` (
  `request_id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `applicant_id` bigint unsigned NOT NULL,
  `request_type` enum('INFO_CHANGE','RESCHEDULE','RETAKE','EXEMPT','DEFERRAL','GRADE_REVIEW','GRADE_CORRECTION') NOT NULL,
  `state` enum('PENDING','IN_REVIEW','APPROVED','REJECTED','WITHDRAWN') NOT NULL DEFAULT 'PENDING',
  `reason` varchar(500) NOT NULL,
  `requested_at` datetime(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  PRIMARY KEY (`request_id`),
  KEY `ix_request_queue` (`state`,`request_type`,`requested_at`,`request_id`),
  KEY `ix_request_applicant` (`applicant_id`,`requested_at`,`request_id`),
  CONSTRAINT `request_ibfk_1` FOREIGN KEY (`applicant_id`) REFERENCES `user_account` (`account_id`)
) ENGINE=InnoDB AUTO_INCREMENT=3 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

/*!40000 ALTER TABLE `request` DISABLE KEYS */;
/*!40000 ALTER TABLE `request` ENABLE KEYS */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `reschedule_req` (
  `request_id` bigint unsigned NOT NULL,
  `schedule_id` bigint unsigned NOT NULL,
  `change_type` enum('MOVE_ALL','MOVE_WEEKS','CANCEL_WEEKS','CHANGE_TEACHER') NOT NULL,
  `original_schedule` json NOT NULL,
  `proposed_schedule` json NOT NULL,
  PRIMARY KEY (`request_id`),
  KEY `schedule_id` (`schedule_id`),
  CONSTRAINT `reschedule_req_ibfk_1` FOREIGN KEY (`request_id`) REFERENCES `request` (`request_id`),
  CONSTRAINT `reschedule_req_ibfk_2` FOREIGN KEY (`schedule_id`) REFERENCES `schedule` (`schedule_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

/*!40000 ALTER TABLE `reschedule_req` DISABLE KEYS */;
/*!40000 ALTER TABLE `reschedule_req` ENABLE KEYS */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `retake_req` (
  `request_id` bigint unsigned NOT NULL,
  `course_code` varchar(20) NOT NULL,
  `term_code` char(11) NOT NULL,
  `replacement_course_code` varchar(20) DEFAULT NULL,
  `study_type` enum('RETAKE','MAKEUP_STUDY') NOT NULL,
  `payment_state` enum('NOT_REQUIRED','PENDING','PAID') NOT NULL DEFAULT 'NOT_REQUIRED',
  `payment_ref` varchar(64) DEFAULT NULL,
  PRIMARY KEY (`request_id`),
  UNIQUE KEY `uq_retake_payment_ref` (`payment_ref`),
  KEY `course_code` (`course_code`),
  KEY `term_code` (`term_code`),
  KEY `replacement_course_code` (`replacement_course_code`),
  CONSTRAINT `retake_req_ibfk_1` FOREIGN KEY (`request_id`) REFERENCES `request` (`request_id`),
  CONSTRAINT `retake_req_ibfk_2` FOREIGN KEY (`course_code`) REFERENCES `course` (`course_code`),
  CONSTRAINT `retake_req_ibfk_3` FOREIGN KEY (`term_code`) REFERENCES `term` (`term_code`),
  CONSTRAINT `retake_req_ibfk_4` FOREIGN KEY (`replacement_course_code`) REFERENCES `course` (`course_code`),
  CONSTRAINT `retake_req_chk_1` CHECK ((((`payment_state` = _utf8mb4'PAID') and (`payment_ref` is not null)) or ((`payment_state` <> _utf8mb4'PAID') and (`payment_ref` is null))))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

/*!40000 ALTER TABLE `retake_req` DISABLE KEYS */;
/*!40000 ALTER TABLE `retake_req` ENABLE KEYS */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `review_req` (
  `request_id` bigint unsigned NOT NULL,
  `grade_id` bigint unsigned NOT NULL,
  `component_id` bigint unsigned DEFAULT NULL,
  `grade_version` int unsigned NOT NULL,
  `result_code` enum('KEEP','CORRECTION_REQUESTED') DEFAULT NULL,
  PRIMARY KEY (`request_id`),
  KEY `grade_id` (`grade_id`),
  KEY `component_id` (`component_id`),
  CONSTRAINT `review_req_ibfk_1` FOREIGN KEY (`request_id`) REFERENCES `request` (`request_id`),
  CONSTRAINT `review_req_ibfk_2` FOREIGN KEY (`grade_id`) REFERENCES `grade` (`grade_id`),
  CONSTRAINT `review_req_ibfk_3` FOREIGN KEY (`component_id`) REFERENCES `grade_component` (`component_id`),
  CONSTRAINT `review_req_chk_1` CHECK ((`grade_version` > 0))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

/*!40000 ALTER TABLE `review_req` DISABLE KEYS */;
/*!40000 ALTER TABLE `review_req` ENABLE KEYS */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `role` (
  `role_code` varchar(24) NOT NULL,
  `role_name` varchar(40) NOT NULL,
  PRIMARY KEY (`role_code`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

/*!40000 ALTER TABLE `role` DISABLE KEYS */;
INSERT INTO `role` VALUES ('ADMIN','管理员'),('STUDENT','学生'),('TEACHER','教师');
/*!40000 ALTER TABLE `role` ENABLE KEYS */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `role_permission` (
  `role_code` varchar(24) NOT NULL,
  `permission_code` varchar(64) NOT NULL,
  PRIMARY KEY (`role_code`,`permission_code`),
  KEY `permission_code` (`permission_code`),
  CONSTRAINT `role_permission_ibfk_1` FOREIGN KEY (`role_code`) REFERENCES `role` (`role_code`),
  CONSTRAINT `role_permission_ibfk_2` FOREIGN KEY (`permission_code`) REFERENCES `permission` (`permission_code`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

/*!40000 ALTER TABLE `role_permission` DISABLE KEYS */;
INSERT INTO `role_permission` VALUES ('TEACHER','roster.own'),('ADMIN','schedule.manage'),('ADMIN','selection.manage'),('STUDENT','selection.self');
/*!40000 ALTER TABLE `role_permission` ENABLE KEYS */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `round_class` (
  `round_id` bigint unsigned NOT NULL,
  `class_no` char(10) NOT NULL,
  PRIMARY KEY (`round_id`,`class_no`),
  KEY `class_no` (`class_no`),
  CONSTRAINT `round_class_ibfk_1` FOREIGN KEY (`round_id`) REFERENCES `selection_round` (`round_id`),
  CONSTRAINT `round_class_ibfk_2` FOREIGN KEY (`class_no`) REFERENCES `admin_class` (`class_no`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

/*!40000 ALTER TABLE `round_class` DISABLE KEYS */;
/*!40000 ALTER TABLE `round_class` ENABLE KEYS */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `round_section` (
  `round_id` bigint unsigned NOT NULL,
  `section_id` bigint unsigned NOT NULL,
  PRIMARY KEY (`round_id`,`section_id`),
  KEY `section_id` (`section_id`),
  CONSTRAINT `round_section_ibfk_1` FOREIGN KEY (`round_id`) REFERENCES `selection_round` (`round_id`),
  CONSTRAINT `round_section_ibfk_2` FOREIGN KEY (`section_id`) REFERENCES `section` (`section_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

/*!40000 ALTER TABLE `round_section` DISABLE KEYS */;
INSERT INTO `round_section` VALUES (1,1),(1,2),(1,3),(2,4);
/*!40000 ALTER TABLE `round_section` ENABLE KEYS */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `schedule` (
  `schedule_id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `section_id` bigint unsigned NOT NULL,
  `room_code` varchar(24) NOT NULL,
  `day_of_week` tinyint unsigned NOT NULL,
  `first_period` tinyint unsigned NOT NULL,
  `last_period` tinyint unsigned NOT NULL,
  `active` tinyint(1) NOT NULL DEFAULT '1',
  PRIMARY KEY (`schedule_id`),
  KEY `ix_schedule_section_active` (`section_id`,`active`),
  KEY `ix_schedule_room_day` (`room_code`,`day_of_week`,`active`,`first_period`),
  CONSTRAINT `schedule_ibfk_1` FOREIGN KEY (`section_id`) REFERENCES `section` (`section_id`),
  CONSTRAINT `schedule_ibfk_2` FOREIGN KEY (`room_code`) REFERENCES `classroom` (`room_code`),
  CONSTRAINT `schedule_chk_1` CHECK ((`day_of_week` between 1 and 7)),
  CONSTRAINT `schedule_chk_2` CHECK ((`active` in (0,1))),
  CONSTRAINT `schedule_chk_3` CHECK (((`first_period` between 1 and 14) and (`last_period` between `first_period` and 14)))
) ENGINE=InnoDB AUTO_INCREMENT=3 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

/*!40000 ALTER TABLE `schedule` DISABLE KEYS */;
INSERT INTO `schedule` VALUES (1,1,'A103',1,1,2,1),(2,2,'A103',2,3,4,1);
/*!40000 ALTER TABLE `schedule` ENABLE KEYS */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `schedule_teacher` (
  `schedule_id` bigint unsigned NOT NULL,
  `teacher_no` varchar(20) NOT NULL,
  PRIMARY KEY (`schedule_id`,`teacher_no`),
  KEY `ix_schedule_teacher_lookup` (`teacher_no`,`schedule_id`),
  CONSTRAINT `schedule_teacher_ibfk_1` FOREIGN KEY (`schedule_id`) REFERENCES `schedule` (`schedule_id`),
  CONSTRAINT `schedule_teacher_ibfk_2` FOREIGN KEY (`teacher_no`) REFERENCES `teacher` (`teacher_no`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

/*!40000 ALTER TABLE `schedule_teacher` DISABLE KEYS */;
INSERT INTO `schedule_teacher` VALUES (1,'T-A'),(2,'T-B');
/*!40000 ALTER TABLE `schedule_teacher` ENABLE KEYS */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `schedule_week` (
  `schedule_id` bigint unsigned NOT NULL,
  `week_no` tinyint unsigned NOT NULL,
  PRIMARY KEY (`schedule_id`,`week_no`),
  CONSTRAINT `schedule_week_ibfk_1` FOREIGN KEY (`schedule_id`) REFERENCES `schedule` (`schedule_id`),
  CONSTRAINT `schedule_week_chk_1` CHECK ((`week_no` between 1 and 30))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

/*!40000 ALTER TABLE `schedule_week` DISABLE KEYS */;
INSERT INTO `schedule_week` VALUES (1,10);
/*!40000 ALTER TABLE `schedule_week` ENABLE KEYS */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `section` (
  `section_id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `offering_no` varchar(32) NOT NULL,
  `course_code` varchar(20) NOT NULL,
  `term_code` char(11) NOT NULL,
  `section_no` varchar(10) NOT NULL,
  `campus_code` varchar(10) NOT NULL,
  `offered_credits` decimal(4,2) NOT NULL,
  `offered_hours` int unsigned NOT NULL,
  `offered_nature` varchar(40) NOT NULL,
  `offered_assessment` enum('EXAM','ASSESSMENT') NOT NULL,
  `offering_kind` enum('PLANNED','PUBLIC_ELECTIVE') NOT NULL DEFAULT 'PLANNED',
  `min_enrollment` smallint unsigned DEFAULT NULL,
  `capacity` smallint unsigned NOT NULL,
  `requires_multimedia` tinyint(1) NOT NULL DEFAULT '0',
  `enrolled_count` smallint unsigned NOT NULL DEFAULT '0',
  `state` enum('DRAFT','SCHEDULED','OPEN','LOCKED','COMPLETED','CANCELLED') NOT NULL DEFAULT 'DRAFT',
  PRIMARY KEY (`section_id`),
  UNIQUE KEY `uq_section_offering` (`offering_no`),
  UNIQUE KEY `uq_section_term_course_no` (`term_code`,`course_code`,`section_no`),
  KEY `ix_section_term_state` (`term_code`,`state`),
  KEY `course_code` (`course_code`),
  KEY `campus_code` (`campus_code`),
  CONSTRAINT `section_ibfk_1` FOREIGN KEY (`course_code`) REFERENCES `course` (`course_code`),
  CONSTRAINT `section_ibfk_2` FOREIGN KEY (`term_code`) REFERENCES `term` (`term_code`),
  CONSTRAINT `section_ibfk_3` FOREIGN KEY (`campus_code`) REFERENCES `campus` (`campus_code`),
  CONSTRAINT `section_chk_1` CHECK ((`offered_credits` >= 0)),
  CONSTRAINT `section_chk_2` CHECK ((`capacity` > 0)),
  CONSTRAINT `section_chk_3` CHECK ((`requires_multimedia` in (0,1))),
  CONSTRAINT `section_chk_4` CHECK ((`enrolled_count` <= `capacity`)),
  CONSTRAINT `section_chk_5` CHECK ((((`offering_kind` = _utf8mb4'PUBLIC_ELECTIVE') and (`min_enrollment` is not null) and (`min_enrollment` between 1 and `capacity`)) or ((`offering_kind` = _utf8mb4'PLANNED') and (`min_enrollment` is null))))
) ENGINE=InnoDB AUTO_INCREMENT=6 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

/*!40000 ALTER TABLE `section` DISABLE KEYS */;
INSERT INTO `section` VALUES (1,'DB26-A','DB26','2026-2027-1','01','CP',3.00,48,'专业课','EXAM','PLANNED',NULL,30,0,2,'LOCKED'),(2,'DB26-B','DB26','2026-2027-1','02','CP',3.00,48,'专业课','EXAM','PLANNED',NULL,30,0,2,'LOCKED'),(3,'LAB26-A','LAB26','2026-2027-1','01','CP',1.00,16,'专业课','ASSESSMENT','PLANNED',NULL,30,0,1,'LOCKED'),(4,'DB25-A','DB25','2025-2026-1','01','CP',3.00,48,'专业课','EXAM','PLANNED',NULL,30,0,1,'COMPLETED');
/*!40000 ALTER TABLE `section` ENABLE KEYS */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `section_class` (
  `section_id` bigint unsigned NOT NULL,
  `class_no` char(10) NOT NULL,
  PRIMARY KEY (`section_id`,`class_no`),
  KEY `class_no` (`class_no`),
  CONSTRAINT `section_class_ibfk_1` FOREIGN KEY (`section_id`) REFERENCES `section` (`section_id`),
  CONSTRAINT `section_class_ibfk_2` FOREIGN KEY (`class_no`) REFERENCES `admin_class` (`class_no`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

/*!40000 ALTER TABLE `section_class` DISABLE KEYS */;
/*!40000 ALTER TABLE `section_class` ENABLE KEYS */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `section_teacher` (
  `section_id` bigint unsigned NOT NULL,
  `teacher_no` varchar(20) NOT NULL,
  `duty` enum('LEAD','CO_LEAD') NOT NULL,
  `lead_guard` tinyint GENERATED ALWAYS AS (if((`duty` = _utf8mb4'LEAD'),1,NULL)) VIRTUAL,
  PRIMARY KEY (`section_id`,`teacher_no`),
  UNIQUE KEY `uq_section_lead` (`section_id`,`lead_guard`),
  KEY `ix_section_teacher_lookup` (`teacher_no`,`section_id`),
  CONSTRAINT `section_teacher_ibfk_1` FOREIGN KEY (`section_id`) REFERENCES `section` (`section_id`),
  CONSTRAINT `section_teacher_ibfk_2` FOREIGN KEY (`teacher_no`) REFERENCES `teacher` (`teacher_no`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

/*!40000 ALTER TABLE `section_teacher` DISABLE KEYS */;
INSERT INTO `section_teacher` (`section_id`, `teacher_no`, `duty`) VALUES (1,'T-A','LEAD'),(1,'T-D','CO_LEAD'),(2,'T-B','LEAD'),(3,'T-A','LEAD'),(4,'T-A','LEAD');
/*!40000 ALTER TABLE `section_teacher` ENABLE KEYS */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `selection_round` (
  `round_id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `term_code` char(11) NOT NULL,
  `round_name` varchar(80) NOT NULL,
  `round_kind` enum('MAIN','ADD_DROP') NOT NULL,
  `starts_at` datetime(3) NOT NULL,
  `ends_at` datetime(3) NOT NULL,
  `credit_limit` decimal(5,2) DEFAULT NULL,
  `state` enum('DRAFT','OPEN','CLOSED') NOT NULL DEFAULT 'DRAFT',
  PRIMARY KEY (`round_id`),
  UNIQUE KEY `uq_round_name` (`term_code`,`round_name`),
  KEY `ix_round_window` (`term_code`,`state`,`starts_at`,`ends_at`),
  CONSTRAINT `selection_round_ibfk_1` FOREIGN KEY (`term_code`) REFERENCES `term` (`term_code`),
  CONSTRAINT `selection_round_chk_1` CHECK ((`credit_limit` > 0)),
  CONSTRAINT `selection_round_chk_2` CHECK ((`ends_at` > `starts_at`))
) ENGINE=InnoDB AUTO_INCREMENT=3 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

/*!40000 ALTER TABLE `selection_round` DISABLE KEYS */;
INSERT INTO `selection_round` VALUES (1,'2026-2027-1','正选','MAIN','2026-09-01 00:00:00.000','2026-09-10 00:00:00.000',NULL,'CLOSED'),(2,'2025-2026-1','正选','MAIN','2025-09-01 00:00:00.000','2025-09-10 00:00:00.000',NULL,'CLOSED');
/*!40000 ALTER TABLE `selection_round` ENABLE KEYS */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `status_change` (
  `change_id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `student_no` char(10) NOT NULL,
  `actor_id` bigint unsigned NOT NULL,
  `change_type` varchar(24) NOT NULL,
  `effective_on` date NOT NULL,
  `old_class_no` char(10) NOT NULL,
  `new_class_no` char(10) NOT NULL,
  `old_state` enum('ACTIVE','SUSPENDED','WITHDRAWN','GRADUATED','COMPLETED') NOT NULL,
  `new_state` enum('ACTIVE','SUSPENDED','WITHDRAWN','GRADUATED','COMPLETED') NOT NULL,
  `reason` varchar(500) NOT NULL,
  `acted_at` datetime(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  PRIMARY KEY (`change_id`),
  KEY `ix_status_student_date` (`student_no`,`effective_on`,`change_id`),
  KEY `actor_id` (`actor_id`),
  KEY `old_class_no` (`old_class_no`),
  KEY `new_class_no` (`new_class_no`),
  CONSTRAINT `status_change_ibfk_1` FOREIGN KEY (`student_no`) REFERENCES `student` (`student_no`),
  CONSTRAINT `status_change_ibfk_2` FOREIGN KEY (`actor_id`) REFERENCES `user_account` (`account_id`),
  CONSTRAINT `status_change_ibfk_3` FOREIGN KEY (`old_class_no`) REFERENCES `admin_class` (`class_no`),
  CONSTRAINT `status_change_ibfk_4` FOREIGN KEY (`new_class_no`) REFERENCES `admin_class` (`class_no`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

/*!40000 ALTER TABLE `status_change` DISABLE KEYS */;
/*!40000 ALTER TABLE `status_change` ENABLE KEYS */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `student` (
  `student_no` char(10) NOT NULL,
  `class_no` char(10) NOT NULL,
  `batch_id` bigint unsigned NOT NULL,
  `student_name` varchar(50) NOT NULL,
  `gender` varchar(16) DEFAULT NULL,
  `birth_date` date DEFAULT NULL,
  `id_document_type` varchar(16) DEFAULT NULL,
  `id_document_cipher` varbinary(512) DEFAULT NULL,
  `ethnicity_code` char(2) DEFAULT NULL,
  `native_place` varchar(100) DEFAULT NULL,
  `political_status_code` char(2) DEFAULT NULL,
  `origin_region` varchar(60) DEFAULT NULL,
  `admission_no` varchar(32) DEFAULT NULL,
  `admitted_on` date NOT NULL,
  `expected_graduation_on` date DEFAULT NULL,
  `phone_cipher` varbinary(512) DEFAULT NULL,
  `email` varchar(254) DEFAULT NULL,
  `address` varchar(250) DEFAULT NULL,
  `name_pinyin` varchar(100) DEFAULT NULL,
  `academic_state` enum('ACTIVE','SUSPENDED','WITHDRAWN','GRADUATED','COMPLETED') NOT NULL DEFAULT 'ACTIVE',
  PRIMARY KEY (`student_no`),
  KEY `ix_student_class_state` (`class_no`,`academic_state`),
  KEY `batch_id` (`batch_id`),
  CONSTRAINT `student_ibfk_1` FOREIGN KEY (`class_no`) REFERENCES `admin_class` (`class_no`),
  CONSTRAINT `student_ibfk_2` FOREIGN KEY (`batch_id`) REFERENCES `import_batch` (`batch_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

/*!40000 ALTER TABLE `student` DISABLE KEYS */;
INSERT INTO `student` VALUES ('S1','CLS',1,'学生甲',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,'2025-09-01',NULL,NULL,NULL,NULL,NULL,'ACTIVE'),('S2','CLS',1,'学生乙',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,'2025-09-01',NULL,NULL,NULL,NULL,NULL,'ACTIVE'),('S3','CLS',1,'学生丙',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,'2025-09-01',NULL,NULL,NULL,NULL,NULL,'ACTIVE'),('S4','CLS',1,'学生丁',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,'2025-09-01',NULL,NULL,NULL,NULL,NULL,'ACTIVE'),('S5','CLS',1,'学生戊',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,'2025-09-01',NULL,NULL,NULL,NULL,NULL,'ACTIVE'),('S6','CLS',1,'学生己',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,'2025-09-01',NULL,NULL,NULL,NULL,NULL,'ACTIVE');
/*!40000 ALTER TABLE `student` ENABLE KEYS */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `teacher` (
  `teacher_no` varchar(20) NOT NULL,
  `teacher_name` varchar(50) NOT NULL,
  `department_code` varchar(10) NOT NULL,
  `job_title` varchar(40) DEFAULT NULL,
  `is_active` tinyint(1) NOT NULL DEFAULT '1',
  `source_system` varchar(32) NOT NULL,
  `synced_at` datetime(3) NOT NULL,
  PRIMARY KEY (`teacher_no`),
  KEY `department_code` (`department_code`),
  CONSTRAINT `teacher_ibfk_1` FOREIGN KEY (`department_code`) REFERENCES `department` (`department_code`),
  CONSTRAINT `teacher_chk_1` CHECK ((`is_active` in (0,1)))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

/*!40000 ALTER TABLE `teacher` DISABLE KEYS */;
INSERT INTO `teacher` VALUES ('T-A','A老师','CS',NULL,1,'fixture','2026-09-01 00:00:00.000'),('T-B','B老师','CS',NULL,1,'fixture','2026-09-01 00:00:00.000'),('T-C','C老师','CS',NULL,1,'fixture','2026-09-01 00:00:00.000'),('T-D','D老师','CS',NULL,1,'fixture','2026-09-01 00:00:00.000');
/*!40000 ALTER TABLE `teacher` ENABLE KEYS */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `term` (
  `term_code` char(11) NOT NULL,
  `starts_on` date NOT NULL,
  `week_count` tinyint unsigned NOT NULL,
  `is_current` tinyint(1) NOT NULL DEFAULT '0',
  `current_guard` tinyint GENERATED ALWAYS AS (if(`is_current`,1,NULL)) VIRTUAL,
  PRIMARY KEY (`term_code`),
  UNIQUE KEY `uq_current_term` (`current_guard`),
  CONSTRAINT `term_chk_1` CHECK ((`week_count` between 1 and 30)),
  CONSTRAINT `term_chk_2` CHECK ((`is_current` in (0,1)))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

/*!40000 ALTER TABLE `term` DISABLE KEYS */;
INSERT INTO `term` (`term_code`, `starts_on`, `week_count`, `is_current`) VALUES ('2025-2026-1','2025-09-01',18,0),('2026-2027-1','2026-09-01',18,1),('2026-2027-2','2027-02-22',18,0);
/*!40000 ALTER TABLE `term` ENABLE KEYS */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `timetable_break` (
  `morning_end` time NOT NULL,
  `afternoon_start` time NOT NULL,
  PRIMARY KEY (`morning_end`),
  CONSTRAINT `timetable_break_chk_1` CHECK ((`morning_end` < `afternoon_start`))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

/*!40000 ALTER TABLE `timetable_break` DISABLE KEYS */;
INSERT INTO `timetable_break` VALUES ('12:15:00','13:00:00');
/*!40000 ALTER TABLE `timetable_break` ENABLE KEYS */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `user_account` (
  `account_id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `login_name` varchar(64) CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_as_cs NOT NULL,
  `password_hash` varchar(255) NOT NULL,
  `student_no` char(10) DEFAULT NULL,
  `teacher_no` varchar(20) DEFAULT NULL,
  `account_state` enum('ACTIVE','LOCKED','DISABLED') NOT NULL DEFAULT 'ACTIVE',
  `last_login_at` datetime(3) DEFAULT NULL,
  PRIMARY KEY (`account_id`),
  UNIQUE KEY `uq_account_login` (`login_name`),
  UNIQUE KEY `uq_account_student` (`student_no`),
  UNIQUE KEY `uq_account_teacher` (`teacher_no`),
  CONSTRAINT `user_account_ibfk_1` FOREIGN KEY (`student_no`) REFERENCES `student` (`student_no`),
  CONSTRAINT `user_account_ibfk_2` FOREIGN KEY (`teacher_no`) REFERENCES `teacher` (`teacher_no`),
  CONSTRAINT `user_account_chk_1` CHECK (((`student_no` is null) or (`teacher_no` is null)))
) ENGINE=InnoDB AUTO_INCREMENT=3 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

/*!40000 ALTER TABLE `user_account` DISABLE KEYS */;
INSERT INTO `user_account` VALUES (1,'fixture-reviewer','fixture-only',NULL,NULL,'ACTIVE',NULL);
/*!40000 ALTER TABLE `user_account` ENABLE KEYS */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `user_role` (
  `account_id` bigint unsigned NOT NULL,
  `role_code` varchar(24) NOT NULL,
  PRIMARY KEY (`account_id`,`role_code`),
  KEY `role_code` (`role_code`),
  CONSTRAINT `user_role_ibfk_1` FOREIGN KEY (`account_id`) REFERENCES `user_account` (`account_id`),
  CONSTRAINT `user_role_ibfk_2` FOREIGN KEY (`role_code`) REFERENCES `role` (`role_code`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

/*!40000 ALTER TABLE `user_role` DISABLE KEYS */;
/*!40000 ALTER TABLE `user_role` ENABLE KEYS */;
SET @saved_cs_client     = @@character_set_client;
/*!50503 SET character_set_client = utf8mb4 */;
/*!50001 CREATE VIEW `v_schedule_slot` AS SELECT
 1 AS `schedule_id`,
 1 AS `section_id`,
 1 AS `term_code`,
 1 AS `room_code`,
 1 AS `day_of_week`,
 1 AS `week_no`,
 1 AS `campus_code`,
 1 AS `first_period`,
 1 AS `last_period`,
 1 AS `starts_at`,
 1 AS `ends_at`*/;
SET character_set_client = @saved_cs_client;
SET @saved_cs_client     = @@character_set_client;
/*!50503 SET character_set_client = utf8mb4 */;
/*!50001 CREATE VIEW `v_student_grade` AS SELECT
 1 AS `student_no`,
 1 AS `course_code`,
 1 AS `course_name`,
 1 AS `course_term`,
 1 AS `grade_term`,
 1 AS `attempt_kind`,
 1 AS `grade_id`,
 1 AS `total_score`,
 1 AS `level_code`,
 1 AS `grade_flag`,
 1 AS `gpa_snapshot`,
 1 AS `credits_snapshot`,
 1 AS `hours_snapshot`,
 1 AS `nature_snapshot`,
 1 AS `passed`,
 1 AS `comparison_score`,
 1 AS `published_at`*/;
SET character_set_client = @saved_cs_client;
SET @saved_cs_client     = @@character_set_client;
/*!50503 SET character_set_client = utf8mb4 */;
/*!50001 CREATE VIEW `v_teacher_eval_result` AS SELECT
 1 AS `teacher_no`,
 1 AS `batch_id`,
 1 AS `section_id`,
 1 AS `target_id`,
 1 AS `eligible_count`,
 1 AS `response_count`,
 1 AS `average_score`,
 1 AS `indicator_id`,
 1 AS `indicator_average`*/;
SET character_set_client = @saved_cs_client;
SET @saved_cs_client     = @@character_set_client;
/*!50503 SET character_set_client = utf8mb4 */;
/*!50001 CREATE VIEW `v_teacher_roster` AS SELECT
 1 AS `teacher_no`,
 1 AS `section_id`,
 1 AS `student_no`,
 1 AS `student_name`,
 1 AS `class_no`,
 1 AS `study_type`,
 1 AS `is_exempt`*/;
SET character_set_client = @saved_cs_client;
/*!50001 DROP VIEW IF EXISTS `preflight_enrollment_result`*/;
/*!50001 SET @saved_cs_client          = @@character_set_client */;
/*!50001 SET @saved_cs_results         = @@character_set_results */;
/*!50001 SET @saved_col_connection     = @@collation_connection */;
/*!50001 SET character_set_client      = utf8mb4 */;
/*!50001 SET character_set_results     = utf8mb4 */;
/*!50001 SET collation_connection      = utf8mb4_0900_ai_ci */;
/*!50001 CREATE ALGORITHM=UNDEFINED */
/*!50013 SQL SECURITY DEFINER */
/*!50001 VIEW `preflight_enrollment_result` AS select `n`.`enrollment_id` AS `enrollment_id`,`n`.`student_no` AS `student_no`,`n`.`state` AS `enrollment_state`,`s`.`course_code` AS `course_code`,`s`.`term_code` AS `origin_term`,`s`.`offered_assessment` AS `assessment`,`t`.`teacher_no` AS `teaching_teacher` from ((`enrollment` `n` join `section` `s` on((`n`.`section_id` = `s`.`section_id`))) join `section_teacher` `t` on(((`t`.`section_id` = `s`.`section_id`) and (`t`.`duty` = 'LEAD')))) */;
/*!50001 SET character_set_client      = @saved_cs_client */;
/*!50001 SET character_set_results     = @saved_cs_results */;
/*!50001 SET collation_connection      = @saved_col_connection */;
/*!50001 DROP VIEW IF EXISTS `v_schedule_slot`*/;
/*!50001 SET @saved_cs_client          = @@character_set_client */;
/*!50001 SET @saved_cs_results         = @@character_set_results */;
/*!50001 SET @saved_col_connection     = @@collation_connection */;
/*!50001 SET character_set_client      = utf8mb4 */;
/*!50001 SET character_set_results     = utf8mb4 */;
/*!50001 SET collation_connection      = utf8mb4_0900_ai_ci */;
/*!50001 CREATE ALGORITHM=UNDEFINED */
/*!50013 SQL SECURITY DEFINER */
/*!50001 VIEW `v_schedule_slot` AS select `m`.`schedule_id` AS `schedule_id`,`m`.`section_id` AS `section_id`,`s`.`term_code` AS `term_code`,`m`.`room_code` AS `room_code`,`m`.`day_of_week` AS `day_of_week`,`w`.`week_no` AS `week_no`,`c`.`campus_code` AS `campus_code`,`m`.`first_period` AS `first_period`,`m`.`last_period` AS `last_period`,`p`.`starts_at` AS `starts_at`,`q`.`ends_at` AS `ends_at` from (((((`schedule` `m` join `section` `s` on((`m`.`section_id` = `s`.`section_id`))) join `schedule_week` `w` on((`m`.`schedule_id` = `w`.`schedule_id`))) join `classroom` `c` on((`m`.`room_code` = `c`.`room_code`))) join `period_time` `p` on(((`p`.`campus_code` = `c`.`campus_code`) and (`p`.`period_no` = `m`.`first_period`)))) join `period_time` `q` on(((`q`.`campus_code` = `c`.`campus_code`) and (`q`.`period_no` = `m`.`last_period`)))) where (0 <> `m`.`active`) */;
/*!50001 SET character_set_client      = @saved_cs_client */;
/*!50001 SET character_set_results     = @saved_cs_results */;
/*!50001 SET collation_connection      = @saved_col_connection */;
/*!50001 DROP VIEW IF EXISTS `v_student_grade`*/;
/*!50001 SET @saved_cs_client          = @@character_set_client */;
/*!50001 SET @saved_cs_results         = @@character_set_results */;
/*!50001 SET @saved_col_connection     = @@collation_connection */;
/*!50001 SET character_set_client      = utf8mb4 */;
/*!50001 SET character_set_results     = utf8mb4 */;
/*!50001 SET collation_connection      = utf8mb4_0900_ai_ci */;
/*!50001 CREATE ALGORITHM=UNDEFINED */
/*!50013 SQL SECURITY DEFINER */
/*!50001 VIEW `v_student_grade` AS select `e`.`student_no` AS `student_no`,`c`.`course_code` AS `course_code`,`c`.`course_name` AS `course_name`,`s`.`term_code` AS `course_term`,`w`.`term_code` AS `grade_term`,`w`.`attempt_kind` AS `attempt_kind`,`g`.`grade_id` AS `grade_id`,`g`.`total_score` AS `total_score`,`g`.`level_code` AS `level_code`,`g`.`grade_flag` AS `grade_flag`,`g`.`gpa_snapshot` AS `gpa_snapshot`,`g`.`credits_snapshot` AS `credits_snapshot`,`g`.`hours_snapshot` AS `hours_snapshot`,`g`.`nature_snapshot` AS `nature_snapshot`,coalesce(`r`.`passed`,0) AS `passed`,coalesce(`g`.`total_score`,`r`.`comparable_score`) AS `comparison_score`,`sh`.`published_at` AS `published_at` from ((((((`grade` `g` join `grade_sheet` `sh` on((`sh`.`sheet_id` = `g`.`sheet_id`))) join `grade_input_window` `w` on((`w`.`window_id` = `sh`.`window_id`))) join `enrollment` `e` on((`e`.`enrollment_id` = `g`.`enrollment_id`))) join `section` `s` on(((`s`.`section_id` = `e`.`section_id`) and ((`sh`.`exam_id` is not null) or (`sh`.`section_id` = `s`.`section_id`))))) join `course` `c` on((`c`.`course_code` = `s`.`course_code`))) left join `gpa_rule` `r` on((`r`.`rule_id` = `g`.`rule_id`))) where ((`sh`.`state` = 'PUBLISHED') and ((`sh`.`exam_id` is null) or exists(select 1 from `exam_candidate` `k` where ((`k`.`exam_id` = `sh`.`exam_id`) and (`k`.`enrollment_id` = `g`.`enrollment_id`)))) and exists(select 1 from (((`enrollment` `pe` join `eval_assignment` `a` on((`a`.`enrollment_id` = `pe`.`enrollment_id`))) join `eval_target` `t` on((`t`.`target_id` = `a`.`target_id`))) join `eval_batch` `b` on((`b`.`batch_id` = `t`.`batch_id`))) where ((`pe`.`student_no` = `e`.`student_no`) and (`b`.`term_code` = `s`.`term_code`) and (`b`.`state` <> 'DRAFT') and exists(select 1 from `evaluation` `v` where (`v`.`assignment_id` = `a`.`assignment_id`)) is false)) is false) */;
/*!50001 SET character_set_client      = @saved_cs_client */;
/*!50001 SET character_set_results     = @saved_cs_results */;
/*!50001 SET collation_connection      = @saved_col_connection */;
/*!50001 DROP VIEW IF EXISTS `v_teacher_eval_result`*/;
/*!50001 SET @saved_cs_client          = @@character_set_client */;
/*!50001 SET @saved_cs_results         = @@character_set_results */;
/*!50001 SET @saved_col_connection     = @@collation_connection */;
/*!50001 SET character_set_client      = utf8mb4 */;
/*!50001 SET character_set_results     = utf8mb4 */;
/*!50001 SET collation_connection      = utf8mb4_0900_ai_ci */;
/*!50001 CREATE ALGORITHM=UNDEFINED */
/*!50013 SQL SECURITY DEFINER */
/*!50001 VIEW `v_teacher_eval_result` AS select `t`.`teacher_no` AS `teacher_no`,`t`.`batch_id` AS `batch_id`,`t`.`section_id` AS `section_id`,`t`.`target_id` AS `target_id`,`r`.`eligible_count` AS `eligible_count`,`r`.`response_count` AS `response_count`,`r`.`average_score` AS `average_score`,`i`.`indicator_id` AS `indicator_id`,`i`.`average_score` AS `indicator_average` from (((`eval_target` `t` join `eval_batch` `b` on((`b`.`batch_id` = `t`.`batch_id`))) join `eval_result` `r` on((`r`.`target_id` = `t`.`target_id`))) left join `eval_indicator_result` `i` on((`i`.`target_id` = `r`.`target_id`))) where (`b`.`state` = 'AGGREGATED') */;
/*!50001 SET character_set_client      = @saved_cs_client */;
/*!50001 SET character_set_results     = @saved_cs_results */;
/*!50001 SET collation_connection      = @saved_col_connection */;
/*!50001 DROP VIEW IF EXISTS `v_teacher_roster`*/;
/*!50001 SET @saved_cs_client          = @@character_set_client */;
/*!50001 SET @saved_cs_results         = @@character_set_results */;
/*!50001 SET @saved_col_connection     = @@collation_connection */;
/*!50001 SET character_set_client      = utf8mb4 */;
/*!50001 SET character_set_results     = utf8mb4 */;
/*!50001 SET collation_connection      = utf8mb4_0900_ai_ci */;
/*!50001 CREATE ALGORITHM=UNDEFINED */
/*!50013 SQL SECURITY DEFINER */
/*!50001 VIEW `v_teacher_roster` AS select `t`.`teacher_no` AS `teacher_no`,`e`.`section_id` AS `section_id`,`e`.`student_no` AS `student_no`,`s`.`student_name` AS `student_name`,`s`.`class_no` AS `class_no`,`e`.`study_type` AS `study_type`,`e`.`is_exempt` AS `is_exempt` from ((`section_teacher` `t` join `enrollment` `e` on((`e`.`section_id` = `t`.`section_id`))) join `student` `s` on((`s`.`student_no` = `e`.`student_no`))) where (`e`.`state` in ('ENROLLED','COMPLETED')) */;
/*!50001 SET character_set_client      = @saved_cs_client */;
/*!50001 SET character_set_results     = @saved_cs_results */;
/*!50001 SET collation_connection      = @saved_col_connection */;
/*!40103 SET TIME_ZONE=@OLD_TIME_ZONE */;

/*!40101 SET SQL_MODE=@OLD_SQL_MODE */;
/*!40014 SET FOREIGN_KEY_CHECKS=@OLD_FOREIGN_KEY_CHECKS */;
/*!40014 SET UNIQUE_CHECKS=@OLD_UNIQUE_CHECKS */;
/*!40101 SET CHARACTER_SET_CLIENT=@OLD_CHARACTER_SET_CLIENT */;
/*!40101 SET CHARACTER_SET_RESULTS=@OLD_CHARACTER_SET_RESULTS */;
/*!40101 SET COLLATION_CONNECTION=@OLD_COLLATION_CONNECTION */;
/*!40111 SET SQL_NOTES=@OLD_SQL_NOTES */;
