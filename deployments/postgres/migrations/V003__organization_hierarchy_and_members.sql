ALTER TABLE departments ADD COLUMN IF NOT EXISTS parent_department_id UUID;
DO $$ BEGIN
 IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname='departments_parent_same_tenant_fk') THEN
  ALTER TABLE departments ADD CONSTRAINT departments_parent_same_tenant_fk
   FOREIGN KEY(tenant_id,parent_department_id) REFERENCES departments(tenant_id,id) ON DELETE RESTRICT;
 END IF;
END $$;
CREATE INDEX IF NOT EXISTS idx_departments_tree ON departments(tenant_id,organization_id,parent_department_id);
ALTER TABLE department_members ADD COLUMN IF NOT EXISTS member_role VARCHAR(24) NOT NULL DEFAULT 'member';
DO $$ BEGIN
 IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname='department_member_role_check') THEN
  ALTER TABLE department_members ADD CONSTRAINT department_member_role_check CHECK(member_role IN ('owner','manager','member'));
 END IF;
END $$;
