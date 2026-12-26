# Source work inventory (SQL Server MES, generated)

## verdandi_monitor
- connections 1 (pooled resets 319), sessions 1, statements 319 (refused 0), kinds cdc 319
- MES tables read: -
- other objects read: cdc.change_tables
  - [cdc] x319 `sql_statement_completed: SELECT CONVERT(varchar(?), MAX(start_lsn), ?), COUNT(*) FROM cdc.change_tables`

## verdandi_capture
- connections 119 (pooled resets 0), sessions 4, statements 22100 (refused 1), kinds cdc 5757, other 8494, read 7676, session 170, session_temp_write 2, write 1
- MES tables read: dbo.defect, dbo.inspection, dbo.lot
- other objects read: #capture_instances, cdc.change_tables, cdc.dbo, cdc.dbo_defect_ct, cdc.dbo_i, cdc.dbo_inspection_ct, cdc.dbo_lo, cdc.dbo_lot_ct, cdc.dbo_mes, cdc.dbo_mes_audit_ct, cdc.lsn_time_mapping, sys.databases, sys.dm_cdc_log_scan_sessions, sys.dm_server_services, sys.fn_cdc_get_column_list, sys.syscolpars, verdandimes.cdc.captured_columns, verdandimes.cdc.change_tables, verdandimes.cdc.lsn_time_mapping
  - refused: Caller is not authorized to initiate the requested action. DBO privileges are required.
  - [other] x6262 `sp_statement_completed: return @lsn_end_time`
  - [read] x6262 `sp_statement_completed: select @lsn_end_time = tran_end_time from [cdc].[lsn_time_mapping] where start_lsn = @lsn`
  - [cdc] x2613 `sp_statement_completed: SELECT MAX(start_lsn) FROM (SELECT TOP ( @P0 + ?) start_lsn FROM [verdandimes].cdc.lsn_time_mapping WHERE start_lsn >= @P1 AND tran_id <`
  - [other] x751 `sp_statement_completed: return ?`
  - [other] x460 `sp_statement_completed: if (isnull(is_srvrolemember(?),?) = ?) and (isnull(is_member(?),?) = ?) and (@role is not null) and (isnull(is_member(@role),?) = ?)`
  - [cdc] x460 `sp_statement_completed: select @quoted_source = [sys].[fn_cdc_get_source](@capture_instance)`
  - [read] x460 `sp_statement_completed: select @quoted_source = quotename(db_name()) + ? + @quoted_source`
  - [cdc] x460 `sp_statement_completed: select @role = [sys].[fn_cdc_get_role](@capture_instance)`
  - [cdc] x460 `sp_statement_completed: if exists ( select name from sys.fn_cdc_get_column_list(@capture_instance) where has_perms_by_name(@quoted_source, ?, ?, quotename(name)`
  - [read] x288 `sp_statement_completed: select @capture_instance = rtrim(@capture_instance)`
  - [cdc] x288 `sp_statement_completed: if ([sys].[fn_cdc_has_select_access](@capture_instance) = ?)`
  - [cdc] x288 `sp_statement_completed: if ([sys].[fn_cdc_is_range_valid](@from_lsn, @to_lsn, @capture_instance) = ?)`
  - [other] x288 `sp_statement_completed: if ((@net_changes is null) or (@net_changes = ?))`
  - [other] x288 `sp_statement_completed: if (@row_filter_option is NULL) or (lower(rtrim(ltrim(@row_filter_option))) not in (?, ?))`
  - [read] x205 `sp_statement_completed: select @max_lsn = ?`

## verdandi_reconcile
- connections 1 (pooled resets 1), sessions 1, statements 1295 (refused 0), kinds cdc 428, other 214, read 651, session 2
- MES tables read: dbo.defect, dbo.inspection
- other objects read: cdc.lsn_time_mapping, sys.columns, sys.index_columns, sys.indexes
  - [cdc] x214 `sql_statement_completed: SELECT sys.fn_cdc_get_max_lsn()`
  - [read] x214 `sp_statement_completed: select @max_lsn = max(start_lsn) from [cdc].[lsn_time_mapping]`
  - [other] x214 `sp_statement_completed: return @max_lsn`
  - [read] x214 `sp_statement_completed: select @max_lsn = ?`
  - [cdc] x214 `sql_statement_completed: SELECT MAX(start_lsn) FROM cdc.lsn_time_mapping WHERE tran_id <> ?`
  - [read] x166 `sp_statement_completed: SELECT TOP (?) CAST(t.[insp_id] AS nvarchar(?)), (SELECT t.[insp_id] AS [insp_id], t.[lot_id] AS [lot_id], CONVERT(varchar(?), t.[measur`
  - [read] x24 `sp_statement_completed: SELECT TOP (?) CAST(t.[lot_id] AS nvarchar(?)), (SELECT t.[line] AS [line], t.[lot_id] AS [lot_id], t.[product] AS [product], CONVERT(va`
  - [read] x20 `sp_statement_completed: SELECT TOP (?) CAST(t.[defect_id] AS nvarchar(?)), (SELECT t.[code] AS [code], t.[defect_id] AS [defect_id], t.[lot_id] AS [lot_id], t.[`
  - [read] x3 `sp_statement_completed: SELECT c.name, TYPE_NAME(c.system_type_id), ISNULL(c.collation_name, ?) FROM sys.indexes i JOIN sys.index_columns ic ON ic.object_id = i`
  - [read] x3 `sp_statement_completed: SELECT c.name FROM sys.columns c WHERE c.object_id = OBJECT_ID(@p1) AND TYPE_NAME(c.system_type_id) IN (?,?,?)`
  - [read] x2 `sql_statement_completed: SELECT TOP (?) CAST(t.[defect_id] AS nvarchar(?)), (SELECT t.[code] AS [code], t.[defect_id] AS [defect_id], t.[lot_id] AS [lot_id], t.`
  - [read] x1 `sql_statement_completed: select ?`
  - [session] x1 `sql_statement_completed: SET TRANSACTION ISOLATION LEVEL READ COMMITTED`
  - [session] x1 `sql_statement_completed: SET LOCK_TIMEOUT ?`
  - [read] x1 `sp_statement_completed: SELECT StatMan([SC0]) FROM (SELECT TOP ? PERCENT [defect_id] AS [SC0] FROM [dbo].[defect] WITH (READUNCOMMITTED) ORDER BY [SC0] ) AS _MS`

## Catalog
- login verdandi_agent_status_login|CERTIFICATE_MAPPED_LOGIN|0|master
- login verdandi_capture|SQL_LOGIN|0|verdandimes
- login verdandi_monitor|SQL_LOGIN|0|verdandimes
- login verdandi_reconcile|SQL_LOGIN|0|verdandimes
- server permission verdandi_agent_status_login|GRANT|CONNECT SQL
- server permission verdandi_agent_status_login|GRANT|VIEW SERVER STATE
- server permission verdandi_capture|GRANT|CONNECT SQL
- server permission verdandi_monitor|GRANT|CONNECT SQL
- server permission verdandi_reconcile|GRANT|CONNECT SQL
- database user verdandi_capture|SQL_USER|dbo
- database user verdandi_monitor|SQL_USER|dbo
- database user verdandi_reconcile|SQL_USER|dbo
- permission verdandi_capture|GRANT|CONNECT|DATABASE
- permission verdandi_capture|GRANT|EXECUTE|dbo.verdandi_agent_running
- permission verdandi_capture|GRANT|SELECT|cdc.captured_columns
- permission verdandi_capture|GRANT|SELECT|cdc.change_tables
- permission verdandi_capture|GRANT|SELECT|dbo.defect
- permission verdandi_capture|GRANT|SELECT|dbo.inspection
- permission verdandi_capture|GRANT|SELECT|dbo.lot
- permission verdandi_capture|GRANT|SELECT|dbo.mes_audit
- permission verdandi_capture|GRANT|VIEW DATABASE PERFORMANCE STATE|DATABASE
- permission verdandi_monitor|GRANT|CONNECT|DATABASE
- permission verdandi_monitor|GRANT|SELECT|cdc.change_tables(capture_instance)
- permission verdandi_monitor|GRANT|SELECT|cdc.change_tables(start_lsn)
- permission verdandi_reconcile|GRANT|CONNECT|DATABASE
- permission verdandi_reconcile|GRANT|SELECT|dbo.defect
- permission verdandi_reconcile|GRANT|SELECT|dbo.inspection
- permission verdandi_reconcile|GRANT|SELECT|dbo.lot
- role verdandi_capture|verdandi_cdc_reader
- settings: is_cdc_enabled|1, recovery_model|SIMPLE, agent_function_signed|1
- capture instances: dbo_defect|verdandi_cdc_reader, dbo_inspection|verdandi_cdc_reader, dbo_lot|verdandi_cdc_reader, dbo_mes_audit|verdandi_cdc_reader
- CDC jobs (type|polling s|retention min): capture|1|0, cleanup|0|4320
- objects owned by Verdandi users: 0
