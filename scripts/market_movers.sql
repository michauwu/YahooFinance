CREATE TABLE `market_movers` (
  `id` int(11) NOT NULL AUTO_INCREMENT,
  `SNPST_DT` date NOT NULL,
  `screen` varchar(20) NOT NULL,
  `symbol` varchar(20) NOT NULL,
  `shortName` varchar(255) DEFAULT NULL,
  `regularMarketPrice` decimal(20,6) DEFAULT NULL,
  `regularMarketChange` decimal(20,6) DEFAULT NULL,
  `regularMarketChangePercent` decimal(20,6) DEFAULT NULL,
  `regularMarketVolume` bigint(20) DEFAULT NULL,
  `averageDailyVolume3Month` bigint(20) DEFAULT NULL,
  `created_at` timestamp NOT NULL DEFAULT current_timestamp(),
  `updated_at` timestamp NOT NULL DEFAULT current_timestamp() ON UPDATE current_timestamp(),
  PRIMARY KEY (`id`),
  UNIQUE KEY `i_snp_scr_sym` (`SNPST_DT`,`screen`,`symbol`),
  KEY `i_snpst_dt` (`SNPST_DT`),
  KEY `i_symbol` (`symbol`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci
