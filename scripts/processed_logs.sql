CREATE TABLE `processed_logs` (
  `log_date` date NOT NULL,
  `issue_count` int(11) NOT NULL DEFAULT 0,
  `processed_at` timestamp NOT NULL DEFAULT current_timestamp() ON UPDATE current_timestamp(),
  PRIMARY KEY (`log_date`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci
