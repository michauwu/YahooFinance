CREATE TABLE `ticker_fetch_issues` (
  `id` int(11) NOT NULL AUTO_INCREMENT,
  `symbol` varchar(20) NOT NULL,
  `log_date` date NOT NULL,
  `issue_type` enum('error','no_data','slow') NOT NULL,
  `detail` varchar(500) DEFAULT NULL,
  `duration_seconds` decimal(6,2) DEFAULT NULL,
  `created_at` timestamp NOT NULL DEFAULT current_timestamp() ON UPDATE current_timestamp(),
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_symbol_date_type` (`symbol`,`log_date`,`issue_type`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci
