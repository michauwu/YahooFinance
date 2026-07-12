CREATE TABLE `finnhub_us_tickers` (
  `symbol` varchar(20) NOT NULL,
  `display_symbol` varchar(20) DEFAULT NULL,
  `description` varchar(255) DEFAULT NULL,
  `type` varchar(50) DEFAULT NULL,
  `mic` varchar(20) DEFAULT NULL,
  `figi` varchar(20) DEFAULT NULL,
  `share_class_figi` varchar(20) DEFAULT NULL,
  `currency` varchar(10) DEFAULT NULL,
  `fetched_date` date NOT NULL COMMENT 'Calendar date of the successful download',
  `updated_at` datetime NOT NULL DEFAULT current_timestamp() ON UPDATE current_timestamp(),
  `active` tinyint(1) NOT NULL DEFAULT 1,
  PRIMARY KEY (`symbol`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_uca1400_ai_ci