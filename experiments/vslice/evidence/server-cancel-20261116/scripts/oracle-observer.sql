-- The observer account of TestCancelServerLive on the local Oracle test source (verdandi-prot-oracle, FREEPDB1),
-- made once as sysdba (MSYS_NO_PATHCONV=1 docker exec -i verdandi-prot-oracle sqlplus -s / as sysdba < this file):
-- reads v$session and ends a session still executing after the observation. Local test fixture password.
ALTER SESSION SET CONTAINER = FREEPDB1;
DECLARE n NUMBER; BEGIN SELECT count(*) INTO n FROM dba_users WHERE username = 'VERDANDI_CANCEL_OBS'; IF n = 0 THEN EXECUTE IMMEDIATE 'CREATE USER verdandi_cancel_obs IDENTIFIED BY "verdandi-prot-only"'; END IF; END;
/
GRANT CREATE SESSION TO verdandi_cancel_obs;
GRANT SELECT ON SYS.V_$SESSION TO verdandi_cancel_obs;
GRANT ALTER SYSTEM TO verdandi_cancel_obs;
EXIT
