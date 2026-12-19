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
