-- 正考成绩更正按原开课学期和考试阶段配置。
SET NAMES utf8mb4;

CREATE TABLE grade_correction_window (
    term_code CHAR(11) NOT NULL,
    exam_period ENUM('BEGINNING','MIDTERM','FINAL') NOT NULL,
    opens_at DATETIME(3) NOT NULL,
    closes_at DATETIME(3) NOT NULL,
    PRIMARY KEY (term_code, exam_period),
    CONSTRAINT fk_grade_correction_window_term FOREIGN KEY (term_code) REFERENCES term (term_code),
    CONSTRAINT ck_grade_correction_window_time CHECK (closes_at > opens_at)
) ENGINE=InnoDB;
