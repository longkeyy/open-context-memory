-- Run once as an administrator. Change both names here and in the service environment if needed.
DEFINE NAMESPACE IF NOT EXISTS memory;
USE NS memory;
DEFINE DATABASE IF NOT EXISTS memory;
USE DB memory;
DEFINE TABLE IF NOT EXISTS memory_partition SCHEMALESS;
DEFINE TABLE IF NOT EXISTS memory_entity SCHEMALESS;
DEFINE TABLE IF NOT EXISTS memory_relation TYPE RELATION FROM memory_entity TO memory_entity SCHEMALESS;
DEFINE TABLE IF NOT EXISTS memory_attribute SCHEMALESS;
DEFINE INDEX IF NOT EXISTS entity_tenant ON memory_entity FIELDS tenant;
DEFINE INDEX IF NOT EXISTS relation_tenant ON memory_relation FIELDS tenant;
DEFINE INDEX IF NOT EXISTS attribute_tenant ON memory_attribute FIELDS tenant;
-- tenant = sha256(compact UTF-8 JSON array [user_id,context_id]).
-- This is an internal projection with all scopes and historical values.
-- Only trusted backend users should have direct read or write access.
-- SELECT name, ->memory_relation->memory_entity.name AS targets FROM memory_entity WHERE tenant = '<hash>';
-- SELECT entity.name, key, value FROM memory_attribute WHERE tenant = '<hash>';

-- Identity rows share the same database. Each record contains one entry object.
DEFINE TABLE IF NOT EXISTS iam_meta SCHEMALESS;
UPSERT iam_meta:version SET rev = rev ?? 0;
DEFINE TABLE IF NOT EXISTS iam_principals SCHEMALESS;
DEFINE TABLE IF NOT EXISTS iam_keys SCHEMALESS;
DEFINE TABLE IF NOT EXISTS iam_web_accounts SCHEMALESS;
DEFINE TABLE IF NOT EXISTS iam_web_sessions SCHEMALESS;
DEFINE TABLE IF NOT EXISTS iam_oauth_clients SCHEMALESS;
DEFINE TABLE IF NOT EXISTS iam_oauth_grants SCHEMALESS;
DEFINE TABLE IF NOT EXISTS iam_oauth_tokens SCHEMALESS;
DEFINE TABLE IF NOT EXISTS iam_oauth_pending SCHEMALESS;
DEFINE INDEX IF NOT EXISTS key_digest ON iam_keys FIELDS entry.digest UNIQUE;
DEFINE INDEX IF NOT EXISTS key_owner ON iam_keys FIELDS entry.user_id,entry.context_id;
DEFINE INDEX IF NOT EXISTS account_uid ON iam_web_accounts FIELDS entry.uid UNIQUE;
DEFINE INDEX IF NOT EXISTS session_uid ON iam_web_sessions FIELDS entry.uid;
DEFINE INDEX IF NOT EXISTS grant_owner ON iam_oauth_grants FIELDS entry.uid,entry.client,entry.resource UNIQUE;
DEFINE INDEX IF NOT EXISTS token_grant ON iam_oauth_tokens FIELDS entry.gid;
