# Source work inventory (MySQL MES, generated)

## verdandi_monitor
- connections 1, threads 1, statements 913, kinds other 304, read 608, session 1
- tables read: -; READ ONLY transactions 0
  - [read] x304 `Prepare: SELECT @@GLOBAL.gtid_executed, GTID_SUBSET(@@GLOBAL.gtid_purged, ?)`
  - [read] x304 `Execute: SELECT @@GLOBAL.gtid_executed, GTID_SUBSET(@@GLOBAL.gtid_purged, ?)`
  - [other] x304 `Close stmt: `
  - [session] x1 `Connect: verdandi_monitor@?.? on using TCP/IP`

## verdandi_capture
- connections 5, threads 5, statements 81, kinds other 8, read 39, replication 1, session 33
- tables read: verdandimes.defect, verdandimes.inspection, verdandimes.lot; READ ONLY transactions 0
  - [session] x10 `SET autocommit=?`
  - [session] x6 `COMMIT`
  - [session] x5 `Connect: verdandi_capture@?.? on using SSL/TLS`
  - [read] x5 `SHOW BINARY LOG STATUS`
  - [other] x4 `/* mysql-connector-j-?.? (Revision: fac9201148ebe3f84a5754cb86ebbacaf1cdce7f) */SELECT @@session.auto_increment_increment AS auto_increment_increment, @@charact`
  - [read] x4 `SHOW GLOBAL VARIABLES LIKE ?`
  - [session] x3 `ROLLBACK`
  - [session] x3 `USE `verdandimes``
  - [read] x3 `SHOW TABLE STATUS LIKE ?`
  - [read] x3 `SELECT CURRENT_TIMESTAMP`
  - [other] x3 `Close stmt: `
  - [session] x2 `Quit: `
  - [read] x1 `SELECT version()`
  - [read] x1 `SHOW VARIABLES`
  - [read] x1 `SELECT ?`

## verdandi_reconcile
- connections 1, threads 1, statements 1773, kinds other 222, read 1108, session 443
- tables read: verdandimes.defect, verdandimes.inspection, verdandimes.lot; READ ONLY transactions 220
  - [read] x660 `SELECT @@GLOBAL.gtid_executed`
  - [other] x222 `Close stmt: `
  - [session] x220 `START TRANSACTION WITH CONSISTENT SNAPSHOT, READ ONLY`
  - [session] x220 `COMMIT`
  - [read] x171 `Prepare: SELECT /*+ MAX_EXECUTION_TIME(?) */ CAST(`insp_id` AS CHAR), JSON_OBJECT(?, `insp_id`, ?, `lot_id`, ?, DATE_FORMAT(`measured_at`, ?), ?, `result`, ?, ``
  - [read] x171 `Execute: SELECT /*+ MAX_EXECUTION_TIME(?) */ CAST(`insp_id` AS CHAR), JSON_OBJECT(?, `insp_id`, ?, `lot_id`, ?, DATE_FORMAT(`measured_at`, ?), ?, `result`, ?, ``
  - [read] x25 `Prepare: SELECT /*+ MAX_EXECUTION_TIME(?) */ CAST(`lot_id` AS CHAR), JSON_OBJECT(?, `line`, ?, `lot_id`, ?, `product`, ?, DATE_FORMAT(`started_at`, ?), ?, `stat`
  - [read] x25 `Execute: SELECT /*+ MAX_EXECUTION_TIME(?) */ CAST(`lot_id` AS CHAR), JSON_OBJECT(?, `line`, ?, `lot_id`, ?, `product`, ?, DATE_FORMAT(`started_at`, ?), ?, `stat`
  - [read] x20 `Prepare: SELECT /*+ MAX_EXECUTION_TIME(?) */ CAST(`defect_id` AS CHAR), JSON_OBJECT(?, `code`, ?, `defect_id`, ?, `lot_id`, ?, `qty`, ?, `station`) FROM `verdan`
  - [read] x20 `Execute: SELECT /*+ MAX_EXECUTION_TIME(?) */ CAST(`defect_id` AS CHAR), JSON_OBJECT(?, `code`, ?, `defect_id`, ?, `lot_id`, ?, `qty`, ?, `station`) FROM `verdan`
  - [read] x3 `Prepare: SELECT k.COLUMN_NAME, c.DATA_TYPE, c.COLUMN_TYPE LIKE ?, COALESCE(c.COLLATION_NAME, ?), COALESCE(co.PAD_ATTRIBUTE, ?) FROM information_schema.KEY_COLUM`
  - [read] x3 `Execute: SELECT k.COLUMN_NAME, c.DATA_TYPE, c.COLUMN_TYPE LIKE ?, COALESCE(c.COLLATION_NAME, ?), COALESCE(co.PAD_ATTRIBUTE, ?) FROM information_schema.KEY_COLUM`
  - [read] x3 `Prepare: SELECT COLUMN_NAME FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = ? AND TABLE_NAME = ? AND DATA_TYPE IN (?, ?)`
  - [read] x3 `Execute: SELECT COLUMN_NAME FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = ? AND TABLE_NAME = ? AND DATA_TYPE IN (?, ?)`
  - [read] x2 `SELECT /*+ MAX_EXECUTION_TIME(?) */ CAST(`defect_id` AS CHAR), JSON_OBJECT(?, `code`, ?, `defect_id`, ?, `lot_id`, ?, `qty`, ?, `station`) FROM `verdandimes`.`d`

## Catalog
- account verdandi_capture@% plugin caching_sha2_password max_user_connections 4 locked N
- account verdandi_monitor@% plugin caching_sha2_password max_user_connections 1 locked N
- account verdandi_reconcile@% plugin caching_sha2_password max_user_connections 1 locked N
- grants verdandi_capture@%: GRANT REPLICATION SLAVE, REPLICATION CLIENT ON *.* TO `verdandi_capture`@`%`; GRANT SELECT ON `verdandimes`.`defect` TO `verdandi_capture`@`%`; GRANT SELECT ON `verdandimes`.`inspection` TO `verdandi_capture`@`%`; GRANT SELECT ON `verdandimes`.`lot` TO `verdandi_capture`@`%`; GRANT SELECT ON `verdandimes`.`mes_audit` TO `verdandi_capture`@`%`
- grants verdandi_monitor@%: GRANT USAGE ON *.* TO `verdandi_monitor`@`%`; GRANT REFERENCES ON `verdandimes`.`defect` TO `verdandi_monitor`@`%`; GRANT REFERENCES ON `verdandimes`.`inspection` TO `verdandi_monitor`@`%`; GRANT REFERENCES ON `verdandimes`.`lot` TO `verdandi_monitor`@`%`
- grants verdandi_reconcile@%: GRANT USAGE ON *.* TO `verdandi_reconcile`@`%`; GRANT SELECT ON `verdandimes`.`defect` TO `verdandi_reconcile`@`%`; GRANT SELECT ON `verdandimes`.`inspection` TO `verdandi_reconcile`@`%`; GRANT SELECT ON `verdandimes`.`lot` TO `verdandi_reconcile`@`%`
- settings: binlog_expire_logs_seconds=2592000, binlog_format=ROW, binlog_row_image=FULL, binlog_row_metadata=FULL, enforce_gtid_consistency=ON, gtid_mode=ON, log_bin=ON, server_id=1, sync_binlog=1
- binlog dump threads now: -; defined objects: {'routine': 0, 'view': 0, 'trigger': 0, 'event': 0}
