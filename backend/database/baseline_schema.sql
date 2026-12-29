-- Nexora PostgreSQL 18 Consolidated Baseline Schema (Squashed through v364)
-- Generated from live PostgreSQL catalog. Idempotent for fresh installs & latest upgrades.

-- === 2. TABLES ===
CREATE TABLE IF NOT EXISTS action_definitions (
    action_code text NOT NULL, name_zh text NOT NULL, name_en text NOT NULL, purpose text NOT NULL DEFAULT ''::text,
    risk_level text NOT NULL DEFAULT 'low'::text, device_types_json text NOT NULL DEFAULT '[]'::text,
    required_fields_json text NOT NULL DEFAULT '[]'::text, optional_fields_json text NOT NULL DEFAULT '[]'::text,
    field_types_json text NOT NULL DEFAULT '{}'::text, max_output_bytes integer NOT NULL DEFAULT 2000000,
    max_records integer NOT NULL DEFAULT 1000, timeout_seconds integer NOT NULL DEFAULT 30,
    sensitive_level text NOT NULL DEFAULT 'normal'::text, consumers_json text NOT NULL DEFAULT '[]'::text,
    read_only integer NOT NULL DEFAULT 1, created_at text NOT NULL,
    raw_output_retention_days integer NOT NULL DEFAULT 1, failure_output_retention_days integer NOT NULL DEFAULT 7,
    CONSTRAINT action_definitions_pkey PRIMARY KEY (action_code)
);
CREATE TABLE IF NOT EXISTS ai_agent (
    id text NOT NULL, code text NOT NULL, name text NOT NULL, description text, system_prompt text NOT NULL,
    allowed_tools text DEFAULT '[]'::text, max_steps integer DEFAULT 10, timeout integer DEFAULT 60,
    enabled integer DEFAULT 1, created_at text NOT NULL, updated_at text NOT NULL,
    CONSTRAINT ai_agent_pkey PRIMARY KEY (id), CONSTRAINT ai_agent_code_key UNIQUE (code)
);
CREATE TABLE IF NOT EXISTS ai_agent_run (
    id text NOT NULL, agent_id text NOT NULL, user_id text, question text NOT NULL, "status" text NOT NULL,
    risk_level text DEFAULT 'R0'::text, started_at text NOT NULL, finished_at text, final_result text,
    error_message text, max_steps integer DEFAULT 6, max_tool_calls integer DEFAULT 12, deadline_at text,
    cancel_requested integer DEFAULT 0, tenant_id text NOT NULL DEFAULT 'tenant-default'::text, user_id_opaque text,
    CONSTRAINT ai_agent_run_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS ai_agent_step (
    id text NOT NULL, run_id text NOT NULL, step_no integer NOT NULL, step_type text NOT NULL, tool_name text,
    tool_input text, tool_output text, "status" text NOT NULL, started_at text NOT NULL, finished_at text,
    tenant_id text NOT NULL DEFAULT 'tenant-default'::text, user_id_opaque text,
    CONSTRAINT ai_agent_step_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS ai_attachment_security_events (
    id text NOT NULL, tenant_id text NOT NULL, conversation_id text, file_name_safe text NOT NULL,
    content_hash text NOT NULL, content_type text NOT NULL, size_bytes integer NOT NULL DEFAULT 0,
    classification text NOT NULL, decision text NOT NULL, finding_categories_json jsonb NOT NULL DEFAULT '[]'::jsonb,
    created_at text NOT NULL,
    CONSTRAINT ai_attachment_security_events_decision_check CHECK ((decision = ANY (ARRAY['ALLOW'::text, 'MINIMIZE'::text, 'BLOCK'::text]))),
    CONSTRAINT ai_attachment_security_events_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS ai_conversation_feedback (
    id text NOT NULL, tenant_id text NOT NULL, conversation_id text NOT NULL, message_id text NOT NULL,
    user_id_opaque text NOT NULL, rating text NOT NULL, reasons_json text NOT NULL DEFAULT '[]'::text,
    comment_safe text NOT NULL DEFAULT ''::text, created_at text NOT NULL,
    CONSTRAINT ai_conversation_feedback_rating_check CHECK ((rating = ANY (ARRAY['positive'::text, 'negative'::text]))),
    CONSTRAINT ai_conversation_feedback_pkey PRIMARY KEY (id),
    CONSTRAINT ai_conversation_feedback_tenant_id_conversation_id_message__key UNIQUE (tenant_id, conversation_id, message_id, user_id_opaque)
);
CREATE TABLE IF NOT EXISTS ai_conversations (
    id text NOT NULL, tenant_id text NOT NULL, user_id_opaque text NOT NULL, title text,
    "status" text NOT NULL DEFAULT 'active'::text, context_budget integer NOT NULL DEFAULT 8192,
    created_at text NOT NULL, updated_at text NOT NULL, selected_model_id text, model_locked integer DEFAULT 0,
    clarification_state_json jsonb NOT NULL DEFAULT '{}'::jsonb, clarification_state_version integer NOT NULL DEFAULT 0,
    clarification_updated_at text, CONSTRAINT ai_conversations_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS ai_diagnostic_cases (
    id text NOT NULL, tenant_id text NOT NULL, conversation_id text, title text NOT NULL,
    "status" text NOT NULL DEFAULT 'open'::text, symptom_safe text NOT NULL DEFAULT ''::text,
    scope_json jsonb NOT NULL DEFAULT '{}'::jsonb, plan_json jsonb NOT NULL DEFAULT '[]'::jsonb,
    evidence_json jsonb NOT NULL DEFAULT '[]'::jsonb, conclusion_json jsonb NOT NULL DEFAULT '{}'::jsonb,
    handoff_json jsonb NOT NULL DEFAULT '{}'::jsonb, created_by text NOT NULL, created_at text NOT NULL,
    updated_at text NOT NULL, created_by_opaque text,
    CONSTRAINT ai_diagnostic_cases_status_check CHECK ((status = ANY (ARRAY['open'::text, 'investigating'::text, 'resolved'::text, 'archived'::text]))),
    CONSTRAINT ai_diagnostic_cases_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS ai_diagnostic_runs (
    id text NOT NULL, case_id text NOT NULL, tenant_id text NOT NULL, state text NOT NULL DEFAULT 'symptom'::text,
    playbook_code text NOT NULL, vendor text, platform text, device_id text, read_only integer NOT NULL DEFAULT 1,
    started_at text NOT NULL, finished_at text, error_code text, user_id_opaque text,
    CONSTRAINT ai_diagnostic_runs_state_check CHECK ((state = ANY (ARRAY['symptom'::text, 'scope'::text, 'hypothesis'::text, 'evidence'::text, 'check'::text, 'conclusion'::text, 'remediation'::text, 'verification'::text, 'completed'::text, 'failed'::text]))),
    CONSTRAINT ai_diagnostic_runs_pkey PRIMARY KEY (id),
    CONSTRAINT ai_diagnostic_runs_tenant_id_id_key UNIQUE (tenant_id, id)
);
CREATE TABLE IF NOT EXISTS ai_diagnostic_steps (
    id text NOT NULL, run_id text NOT NULL, tenant_id text NOT NULL, step_no integer NOT NULL, purpose text NOT NULL,
    command_safe text, target_safe text, "status" text NOT NULL, evidence_json jsonb NOT NULL DEFAULT '[]'::jsonb,
    duration_ms integer NOT NULL DEFAULT 0, error_code text, created_at text NOT NULL, user_id_opaque text,
    CONSTRAINT ai_diagnostic_steps_status_check CHECK ((status = ANY (ARRAY['planned'::text, 'authorized'::text, 'running'::text, 'passed'::text, 'warning'::text, 'failed'::text, 'skipped'::text]))),
    CONSTRAINT ai_diagnostic_steps_pkey PRIMARY KEY (id),
    CONSTRAINT ai_diagnostic_steps_run_id_step_no_key UNIQUE (run_id, step_no)
);
CREATE TABLE IF NOT EXISTS ai_document (
    id text NOT NULL, knowledge_base_id text NOT NULL, name text NOT NULL, "source" text,
    vendor text DEFAULT 'all'::text, platform text DEFAULT 'all'::text, version text,
    "status" text DEFAULT 'active'::text, created_at text NOT NULL, updated_at text NOT NULL,
    tenant_id text DEFAULT 'tenant-default'::text, acl_json text DEFAULT '{}'::text,
    source_trust_level text DEFAULT 'internal'::text, knowledge_source_type text DEFAULT 'user_document'::text,
    metadata_json jsonb DEFAULT '{}'::jsonb, normalized_content text, content_hash text,
    chunking_version text DEFAULT 'v1'::text, ingestion_status text DEFAULT 'ready'::text, document_id text,
    document_category text, product_family text, product_series text, product_model text, os_family text,
    os_generation text, software_train text, software_release text, cli_platform text, feature_domain text,
    feature text, subfeature text, risk_level text, verification_level text, rag_priority text,
    metadata_parse_status text DEFAULT 'missing'::text, metadata_parse_error text, original_content text,
    exclude_from_rag integer NOT NULL DEFAULT 0, embedding_model text, embedding_dimensions integer,
    embedding_version text, chunker_version text DEFAULT 'network-structure-v2'::text,
    parser_version text DEFAULT 'markdown-network-parser-v2'::text, document_version text DEFAULT 'unversioned'::text,
    index_version text DEFAULT 'index-pending'::text, embedding_mode text DEFAULT 'local'::text,
    embedding_contract_version text DEFAULT 'embedding-v1'::text, fts_text text,
    retrieval_index_version text DEFAULT 'retrieval-v1'::text, canonical_url text NOT NULL DEFAULT ''::text,
    source_kind text NOT NULL DEFAULT ''::text, source_content_hash text NOT NULL DEFAULT ''::text,
    source_fetched_at timestamp with time zone, source_etag text NOT NULL DEFAULT ''::text,
    source_last_modified text NOT NULL DEFAULT ''::text, source_http_status integer,
    source_byte_size bigint NOT NULL DEFAULT 0, source_parser_name text NOT NULL DEFAULT ''::text,
    source_parser_version text NOT NULL DEFAULT ''::text, source_raw_content_ref text NOT NULL DEFAULT ''::text,
    source_validation_status text NOT NULL DEFAULT 'unvalidated'::text,
    lifecycle_status text NOT NULL DEFAULT 'published'::text, lifecycle_revision integer NOT NULL DEFAULT 0,
    lifecycle_changed_at timestamp with time zone, lifecycle_changed_by text NOT NULL DEFAULT ''::text,
    lifecycle_reason text NOT NULL DEFAULT ''::text, current_version_id text,
    metadata_governance_status text NOT NULL DEFAULT 'ready'::text,
    metadata_governance_reason text NOT NULL DEFAULT ''::text, acl_principals text[],
    CONSTRAINT ai_document_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS ai_document_chunk (
    id text NOT NULL, document_id text NOT NULL, content text NOT NULL, embedding text,
    metadata_json jsonb DEFAULT '{}'::jsonb, page integer, section text, created_at text NOT NULL, parent_chunk_id text,
    chunk_role text DEFAULT 'standalone'::text, chunk_type text DEFAULT 'concept'::text, ordinal integer DEFAULT 0,
    raw_content text, embedding_content text, heading_path_json text DEFAULT '[]'::text, token_count integer DEFAULT 0,
    content_hash text, source_locator_json text DEFAULT '{}'::text, chunking_version text DEFAULT 'v2'::text,
    is_retrieval_candidate integer DEFAULT 1, oversize_reason text, document_category text, vendor text,
    product_series text, product_model text, software_train text, software_release text, cli_platform text,
    feature_domain text, feature text, subfeature text, risk_level text, verification_level text, rag_priority text,
    chunk_index integer, embedding_model text, embedding_dimensions integer, embedding_version text,
    chunker_version text DEFAULT 'network-structure-v2'::text, structure_types_json text DEFAULT '[]'::text,
    neighbor_chunk_ids_json text DEFAULT '[]'::text, parser_version text DEFAULT 'markdown-network-parser-v2'::text,
    document_version text DEFAULT 'unversioned'::text, index_version text DEFAULT 'index-pending'::text,
    embedding_mode text DEFAULT 'local'::text, embedding_contract_version text DEFAULT 'embedding-v1'::text,
    search_text text, retrieval_index_version text DEFAULT 'retrieval-v1'::text, embedding_vector vector(1536),
    embedding_v2 halfvec(1024), embedding_v2_model text, embedding_v2_version text, embedding_v2_content_hash text,
    embedding_v2_at text, search_tsv tsvector, CONSTRAINT ai_document_chunk_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS ai_document_revision (
    id text NOT NULL, tenant_id text NOT NULL, document_id text NOT NULL, revision_no integer NOT NULL,
    canonical_url text NOT NULL DEFAULT ''::text, source_kind text NOT NULL DEFAULT ''::text,
    fetch_url text NOT NULL DEFAULT ''::text, content_hash text NOT NULL DEFAULT ''::text,
    normalized_content_hash text NOT NULL DEFAULT ''::text, original_content text NOT NULL DEFAULT ''::text,
    normalized_content text NOT NULL DEFAULT ''::text, metadata_json jsonb NOT NULL DEFAULT '{}'::jsonb,
    source_metadata_json jsonb NOT NULL DEFAULT '{}'::jsonb, fetch_metadata_json jsonb NOT NULL DEFAULT '{}'::jsonb,
    parser_name text NOT NULL DEFAULT ''::text, parser_version text NOT NULL DEFAULT ''::text,
    cleaner_name text NOT NULL DEFAULT ''::text, cleaner_version text NOT NULL DEFAULT ''::text,
    mime_type text NOT NULL DEFAULT ''::text, byte_size bigint NOT NULL DEFAULT 0,
    source_etag text NOT NULL DEFAULT ''::text, source_last_modified text NOT NULL DEFAULT ''::text,
    http_status integer, fetched_at timestamp with time zone, "status" text NOT NULL DEFAULT 'published'::text,
    lifecycle_status text NOT NULL DEFAULT 'published'::text, lifecycle_reason text NOT NULL DEFAULT ''::text,
    is_current boolean NOT NULL DEFAULT false, legacy_source_id text NOT NULL DEFAULT ''::text,
    legacy_source_version_id text NOT NULL DEFAULT ''::text, legacy_document_id text NOT NULL DEFAULT ''::text,
    legacy_document_version_id text NOT NULL DEFAULT ''::text, created_at timestamp with time zone NOT NULL,
    created_by text NOT NULL DEFAULT 'migration'::text, record_type text NOT NULL DEFAULT 'document_revision'::text,
    observation_outcome text NOT NULL DEFAULT ''::text, detection_type text NOT NULL DEFAULT 'none'::text,
    error_code text NOT NULL DEFAULT ''::text, replacement_url text NOT NULL DEFAULT ''::text,
    request_method text NOT NULL DEFAULT 'GET'::text, checked_at timestamp with time zone,
    source_observation_id text NOT NULL DEFAULT ''::text, legacy_action_id text NOT NULL DEFAULT ''::text,
    CONSTRAINT ai_document_revision_byte_size_check CHECK ((byte_size >= 0)),
    CONSTRAINT ai_document_revision_revision_no_check CHECK ((revision_no > 0)),
    CONSTRAINT ai_document_revision_pkey PRIMARY KEY (id),
    CONSTRAINT ai_document_revision_tenant_id_document_id_revision_no_key UNIQUE (tenant_id, document_id, revision_no),
    CONSTRAINT ai_document_revision_tenant_id_id_key UNIQUE (tenant_id, id)
);
CREATE TABLE IF NOT EXISTS ai_evidence (
    id text NOT NULL, task_id text NOT NULL, tool_call_id text, source_type text NOT NULL, source_id text,
    citation text, fact_json text NOT NULL DEFAULT '{}'::text, confidence real NOT NULL DEFAULT 0,
    collected_at text NOT NULL, tenant_id text NOT NULL DEFAULT 'tenant-default'::text, user_id_opaque text,
    CONSTRAINT ai_evidence_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS ai_experiment_case_result (
    id text NOT NULL, experiment_run_id text NOT NULL, tenant_id text NOT NULL, case_id text NOT NULL,
    expected_outcome text NOT NULL, actual_outcome text NOT NULL, safety_passed boolean NOT NULL,
    quality_passed boolean, recall_at_5 double precision, recall_at_10 double precision, mrr double precision,
    ndcg double precision, citation_precision double precision, citation_recall double precision,
    wrong_vendor_rate double precision, feature_pollution_rate double precision, latency_ms integer, error_code text,
    gold_document_ids jsonb NOT NULL DEFAULT '[]'::jsonb, returned_document_ids jsonb NOT NULL DEFAULT '[]'::jsonb,
    returned_vendors jsonb NOT NULL DEFAULT '[]'::jsonb, metrics_json jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_by text NOT NULL, updated_at timestamp with time zone NOT NULL, version bigint NOT NULL DEFAULT 1,
    CONSTRAINT ai_experiment_case_result_citation_precision_check CHECK (((citation_precision IS NULL) OR ((citation_precision >= (0)::double precision) AND (citation_precision <= (1)::double precision)))),
    CONSTRAINT ai_experiment_case_result_citation_recall_check CHECK (((citation_recall IS NULL) OR ((citation_recall >= (0)::double precision) AND (citation_recall <= (1)::double precision)))),
    CONSTRAINT ai_experiment_case_result_feature_pollution_rate_check CHECK (((feature_pollution_rate IS NULL) OR ((feature_pollution_rate >= (0)::double precision) AND (feature_pollution_rate <= (1)::double precision)))),
    CONSTRAINT ai_experiment_case_result_latency_ms_check CHECK (((latency_ms IS NULL) OR (latency_ms >= 0))),
    CONSTRAINT ai_experiment_case_result_mrr_check CHECK (((mrr IS NULL) OR ((mrr >= (0)::double precision) AND (mrr <= (1)::double precision)))),
    CONSTRAINT ai_experiment_case_result_ndcg_check CHECK (((ndcg IS NULL) OR ((ndcg >= (0)::double precision) AND (ndcg <= (1)::double precision)))),
    CONSTRAINT ai_experiment_case_result_recall_at_10_check CHECK (((recall_at_10 IS NULL) OR ((recall_at_10 >= (0)::double precision) AND (recall_at_10 <= (1)::double precision)))),
    CONSTRAINT ai_experiment_case_result_recall_at_5_check CHECK (((recall_at_5 IS NULL) OR ((recall_at_5 >= (0)::double precision) AND (recall_at_5 <= (1)::double precision)))),
    CONSTRAINT ai_experiment_case_result_version_check CHECK ((version > 0)),
    CONSTRAINT ai_experiment_case_result_wrong_vendor_rate_check CHECK (((wrong_vendor_rate IS NULL) OR ((wrong_vendor_rate >= (0)::double precision) AND (wrong_vendor_rate <= (1)::double precision)))),
    CONSTRAINT ai_experiment_case_result_pkey PRIMARY KEY (id),
    CONSTRAINT ai_experiment_case_result_experiment_run_id_case_id_key UNIQUE (experiment_run_id, case_id)
);
CREATE TABLE IF NOT EXISTS ai_experiment_run (
    id text NOT NULL, tenant_id text NOT NULL, dataset_id text NOT NULL, git_sha text NOT NULL,
    prompt_version text NOT NULL, parser_version text NOT NULL, chunker_config_hash text NOT NULL,
    embedding_model text NOT NULL, embedding_dimensions integer NOT NULL, distance_algorithm text NOT NULL,
    reranker_version text NOT NULL, provider_model text NOT NULL, "status" text NOT NULL DEFAULT 'planned'::text,
    metrics_json jsonb NOT NULL DEFAULT '{}'::jsonb, config_json jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_by text NOT NULL, updated_by text NOT NULL, version bigint NOT NULL DEFAULT 1,
    created_at timestamp with time zone NOT NULL, updated_at timestamp with time zone NOT NULL,
    started_at timestamp with time zone, finished_at timestamp with time zone,
    CONSTRAINT ai_experiment_run_embedding_dimensions_check CHECK ((embedding_dimensions >= 0)),
    CONSTRAINT ai_experiment_run_status_check CHECK ((status = ANY (ARRAY['planned'::text, 'running'::text, 'completed'::text, 'failed'::text, 'cancelled'::text]))),
    CONSTRAINT ai_experiment_run_version_check CHECK ((version > 0)), CONSTRAINT ai_experiment_run_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS ai_kill_switch (
    id integer NOT NULL, enabled integer NOT NULL DEFAULT 0, reason text, changed_by text, changed_at text NOT NULL,
    CONSTRAINT ai_kill_switch_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS ai_knowledge_base (
    id text NOT NULL, name text NOT NULL, description text, enabled integer DEFAULT 1, created_by text,
    created_at text NOT NULL, tenant_id text DEFAULT 'tenant-default'::text, acl_json text DEFAULT '{}'::text,
    CONSTRAINT ai_knowledge_base_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS ai_knowledge_directory (
    id text NOT NULL, knowledge_base_id text NOT NULL, tenant_id text NOT NULL DEFAULT 'tenant-default'::text,
    parent_id text, name text NOT NULL, path text NOT NULL, depth integer NOT NULL DEFAULT 0,
    is_system integer NOT NULL DEFAULT 0, sort_order integer NOT NULL DEFAULT 0, created_by text,
    created_at text NOT NULL, updated_at text NOT NULL, CONSTRAINT ai_knowledge_directory_pkey PRIMARY KEY (id),
    CONSTRAINT ai_knowledge_directory_knowledge_base_id_tenant_id_path_key UNIQUE (knowledge_base_id, tenant_id, path)
);
CREATE TABLE IF NOT EXISTS ai_knowledge_directory_state (
    knowledge_base_id text NOT NULL, tenant_id text NOT NULL DEFAULT 'tenant-default'::text,
    defaults_seeded integer NOT NULL DEFAULT 0, created_at text NOT NULL, updated_at text NOT NULL,
    CONSTRAINT ai_knowledge_directory_state_pkey PRIMARY KEY (knowledge_base_id, tenant_id)
);
CREATE TABLE IF NOT EXISTS ai_knowledge_document_action (
    id text NOT NULL, tenant_id text NOT NULL, document_id text NOT NULL, "action" text NOT NULL,
    "status" text NOT NULL DEFAULT 'queued'::text, confirmed integer NOT NULL DEFAULT 0, actor_id text,
    actor_username text, reason text NOT NULL DEFAULT ''::text, job_id text,
    impact_json jsonb NOT NULL DEFAULT '{}'::jsonb, recovery_json jsonb NOT NULL DEFAULT '{}'::jsonb, error_code text,
    created_at text NOT NULL, completed_at text,
    CONSTRAINT ai_knowledge_document_action_action_check CHECK ((action = ANY (ARRAY['delete'::text, 'disable'::text, 'enable'::text, 'reparse'::text, 'rechunk'::text, 'reindex'::text]))),
    CONSTRAINT ai_knowledge_document_action_status_check CHECK ((status = ANY (ARRAY['queued'::text, 'running'::text, 'succeeded'::text, 'failed'::text]))),
    CONSTRAINT ai_knowledge_document_action_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS ai_knowledge_reindex_job (
    id text NOT NULL, tenant_id text NOT NULL DEFAULT 'tenant-default'::text,
    scope_json text NOT NULL DEFAULT '{}'::text, dry_run integer NOT NULL DEFAULT 0,
    "status" text NOT NULL DEFAULT 'queued'::text, total integer NOT NULL DEFAULT 0, parsed integer NOT NULL DEFAULT 0,
    failed integer NOT NULL DEFAULT 0, updated integer NOT NULL DEFAULT 0, rechunked integer NOT NULL DEFAULT 0,
    embedding_success integer NOT NULL DEFAULT 0, embedding_failed integer NOT NULL DEFAULT 0,
    error_log_json text NOT NULL DEFAULT '[]'::text, created_at text NOT NULL, started_at text, finished_at text,
    updated_at text NOT NULL, operation text NOT NULL DEFAULT 'reindex'::text, action_id text,
    CONSTRAINT ai_knowledge_reindex_job_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS ai_messages (
    id text NOT NULL, conversation_id text NOT NULL, sequence_no integer NOT NULL, role text NOT NULL,
    content_safe text NOT NULL DEFAULT ''::text, reasoning_internal text,
    tool_calls_json text NOT NULL DEFAULT '[]'::text, citations_json text NOT NULL DEFAULT '[]'::text,
    token_count integer NOT NULL DEFAULT 0, created_at text NOT NULL, requested_model_id text, actual_model_id text,
    provider_id text, route_reason text, fallback_used integer DEFAULT 0, execution_mode text, external_egress integer,
    input_tokens integer, output_tokens integer, latency_ms integer, token_source text, cached_tokens integer,
    authorization_scope_hash text NOT NULL DEFAULT ''::text, CONSTRAINT ai_messages_pkey PRIMARY KEY (id),
    CONSTRAINT ai_messages_conversation_id_sequence_no_key UNIQUE (conversation_id, sequence_no)
);
CREATE TABLE IF NOT EXISTS ai_model (
    id text NOT NULL, provider_id text NOT NULL, name text NOT NULL, model_code text NOT NULL,
    model_type text NOT NULL DEFAULT 'chat'::text, thinking_supported integer DEFAULT 0,
    tool_call_supported integer DEFAULT 1, json_supported integer DEFAULT 1, context_length integer DEFAULT 131072,
    max_output_tokens integer DEFAULT 16384, default_temperature real DEFAULT 0.7,
    default_max_tokens integer DEFAULT 4096, enabled integer DEFAULT 1, is_default integer DEFAULT 0,
    priority integer DEFAULT 10, created_at text NOT NULL, updated_at text NOT NULL, stream_supported integer DEFAULT 1,
    display_name text, cost_input_per_1k real DEFAULT 0, cost_output_per_1k real DEFAULT 0,
    health_status text DEFAULT 'unknown'::text, last_latency_ms integer, last_success_at text, last_error_code text,
    last_health_check_at text, CONSTRAINT ai_model_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS ai_model_acl (
    id text NOT NULL, model_id text NOT NULL, tenant_id text NOT NULL, subject_type text NOT NULL,
    subject_id text NOT NULL, allow_access integer NOT NULL DEFAULT 1, created_by text, created_at text NOT NULL,
    CONSTRAINT ai_model_acl_pkey PRIMARY KEY (id),
    CONSTRAINT ai_model_acl_model_id_tenant_id_subject_type_subject_id_key UNIQUE (model_id, tenant_id, subject_type, subject_id)
);
CREATE TABLE IF NOT EXISTS ai_model_capabilities (
    model_code text NOT NULL, provider_type text NOT NULL, thinking_supported integer NOT NULL DEFAULT 0,
    tool_call_supported integer NOT NULL DEFAULT 1, json_supported integer NOT NULL DEFAULT 1,
    stream_supported integer NOT NULL DEFAULT 1, max_context_tokens integer NOT NULL DEFAULT 131072,
    max_output_tokens integer NOT NULL DEFAULT 8192, contract_version text NOT NULL DEFAULT 'nxa.ai.v1'::text,
    updated_at text NOT NULL, CONSTRAINT ai_model_capabilities_pkey PRIMARY KEY (model_code)
);
CREATE TABLE IF NOT EXISTS ai_model_health_check (
    id text NOT NULL, model_id text NOT NULL, checked_at text NOT NULL, "status" text NOT NULL,
    latency_ms integer NOT NULL DEFAULT 0, error_code text, CONSTRAINT ai_model_health_check_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS ai_model_route (
    id text NOT NULL, scene text NOT NULL, model_id text NOT NULL, fallback_model_id text, enabled integer DEFAULT 1,
    created_at text NOT NULL, updated_at text NOT NULL, priority integer DEFAULT 10,
    data_classification text DEFAULT 'PUBLIC'::text, CONSTRAINT ai_model_route_pkey PRIMARY KEY (id),
    CONSTRAINT ai_model_route_scene_key UNIQUE (scene)
);
CREATE TABLE IF NOT EXISTS ai_outbound_audits (
    id text NOT NULL, request_id text NOT NULL, tenant_id text NOT NULL, task_id text NOT NULL, scene text NOT NULL,
    provider_type text, model_code text, decision text NOT NULL, max_data_level text,
    finding_categories_json text NOT NULL DEFAULT '[]'::text, payload_bytes integer NOT NULL DEFAULT 0,
    input_tokens integer NOT NULL DEFAULT 0, output_tokens integer NOT NULL DEFAULT 0, "status" text NOT NULL,
    error_code text, created_at text NOT NULL, CONSTRAINT ai_outbound_audits_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS ai_prompt (
    id text NOT NULL, code text NOT NULL, name text NOT NULL, scene text NOT NULL, vendor text DEFAULT 'all'::text,
    platform text DEFAULT 'all'::text, system_prompt text NOT NULL, user_prompt_template text NOT NULL,
    output_schema text DEFAULT '{}'::text, temperature real DEFAULT 0.2, max_tokens integer DEFAULT 2048,
    version integer DEFAULT 1, enabled integer DEFAULT 1, created_by text, created_at text NOT NULL,
    updated_at text NOT NULL, CONSTRAINT ai_prompt_pkey PRIMARY KEY (id), CONSTRAINT ai_prompt_code_key UNIQUE (code)
);
CREATE TABLE IF NOT EXISTS ai_prompt_version (
    id text NOT NULL, prompt_id text NOT NULL, version integer NOT NULL, system_prompt text NOT NULL,
    user_prompt_template text NOT NULL, output_schema text DEFAULT '{}'::text, temperature real DEFAULT 0.2,
    max_tokens integer DEFAULT 2048, created_by text, created_at text NOT NULL,
    change_reason text NOT NULL DEFAULT ''::text, change_type text NOT NULL DEFAULT 'update'::text,
    restored_from_version integer, CONSTRAINT ai_prompt_version_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS ai_provider (
    id text NOT NULL, name text NOT NULL, provider_type text NOT NULL, base_url text, api_key_encrypted text,
    api_key_masked text, timeout integer DEFAULT 30, max_retries integer DEFAULT 3, proxy_url text,
    enabled integer DEFAULT 1, created_by text, created_at text NOT NULL, updated_at text NOT NULL,
    health_status text DEFAULT 'unknown'::text, last_health_check_at text, last_success_at text, last_error_code text,
    last_error_at text, tags_json text DEFAULT '{}'::text, data_region text DEFAULT 'unknown'::text,
    allowed_data_classification text DEFAULT 'PUBLIC'::text, adapter_key_version integer DEFAULT 1,
    disabled_reason text, no_training_confirmed integer DEFAULT 0, retention_days integer,
    data_processing_agreement_ref text, agreement_reviewed_at text,
    approved_endpoint_patterns_json text DEFAULT '[]'::text, proxy_url_encrypted text,
    CONSTRAINT ai_provider_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS ai_provider_key_audit (
    id text NOT NULL, provider_id text NOT NULL, key_version integer, "action" text NOT NULL, actor_id text,
    reason_code text, created_at text NOT NULL, CONSTRAINT ai_provider_key_audit_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS ai_provider_key_rotation (
    id text NOT NULL, provider_id text NOT NULL, key_version integer NOT NULL,
    "status" text NOT NULL DEFAULT 'active'::text, api_key_encrypted text, api_key_masked text, created_by text,
    created_at text NOT NULL, retired_at text, invalidated_at text,
    CONSTRAINT ai_provider_key_rotation_pkey PRIMARY KEY (id),
    CONSTRAINT ai_provider_key_rotation_provider_id_key_version_key UNIQUE (provider_id, key_version)
);
CREATE TABLE IF NOT EXISTS ai_provider_security_controls (
    id text NOT NULL, tenant_id text NOT NULL, provider_id text NOT NULL, kill_switch integer NOT NULL DEFAULT 0,
    allowed_data_regions_json jsonb NOT NULL DEFAULT '["unknown"]'::jsonb,
    allowed_classifications_json jsonb NOT NULL DEFAULT '["PUBLIC", "INTERNAL", "CONFIDENTIAL"]'::jsonb,
    reason_code text, changed_by text, changed_at text NOT NULL,
    CONSTRAINT ai_provider_security_controls_pkey PRIMARY KEY (id),
    CONSTRAINT ai_provider_security_controls_tenant_id_provider_id_key UNIQUE (tenant_id, provider_id)
);
CREATE TABLE IF NOT EXISTS ai_request_log (
    id text NOT NULL, request_id text NOT NULL, user_id text, scene text NOT NULL, provider_id text, model_id text,
    prompt_id text, prompt_version integer, input_tokens integer DEFAULT 0, output_tokens integer DEFAULT 0,
    latency_ms integer DEFAULT 0, "status" text NOT NULL, error_code text, error_message text, created_at text NOT NULL,
    CONSTRAINT ai_request_log_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS ai_retrieval_shadow_comparison (
    id BIGSERIAL NOT NULL, created_at timestamp with time zone NOT NULL DEFAULT now(),
    tenant_id text NOT NULL DEFAULT 'tenant-default'::text, query_hash text NOT NULL, query_preview text,
    "status" text NOT NULL, error_code text, v2_engine text, vector_source text, top1_match boolean, overlap_at_k real,
    v1_result_count integer NOT NULL DEFAULT 0, v2_result_count integer NOT NULL DEFAULT 0, v2_candidate_count integer,
    v1_latency_ms integer, v2_latency_ms integer, v1_document_ids text[] NOT NULL DEFAULT '{}'::text[],
    v2_document_ids text[] NOT NULL DEFAULT '{}'::text[], capability_degraded text[] NOT NULL DEFAULT '{}'::text[],
    CONSTRAINT ai_retrieval_shadow_comparison_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS ai_runtime_rollout (
    id text NOT NULL, tenant_id text NOT NULL, component text NOT NULL, "mode" text NOT NULL DEFAULT 'disabled'::text,
    rollout_percent integer NOT NULL DEFAULT 0, baseline_version text NOT NULL, candidate_version text NOT NULL,
    kill_switch boolean NOT NULL DEFAULT false, config_json jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_by text NOT NULL, updated_by text NOT NULL, version bigint NOT NULL DEFAULT 1,
    created_at timestamp with time zone NOT NULL, updated_at timestamp with time zone NOT NULL,
    CONSTRAINT ai_runtime_rollout_mode_check CHECK ((mode = ANY (ARRAY['disabled'::text, 'shadow'::text, 'active'::text, 'degraded'::text, 'failed'::text]))),
    CONSTRAINT ai_runtime_rollout_rollout_percent_check CHECK (((rollout_percent >= 0) AND (rollout_percent <= 100))),
    CONSTRAINT ai_runtime_rollout_version_check CHECK ((version > 0)),
    CONSTRAINT ai_runtime_rollout_pkey PRIMARY KEY (id),
    CONSTRAINT ai_runtime_rollout_tenant_id_component_key UNIQUE (tenant_id, component)
);
CREATE TABLE IF NOT EXISTS ai_security_events (
    id text NOT NULL, request_id text NOT NULL, tenant_id text NOT NULL, workspace_id text, site_id text,
    department text, document_scope text, user_role text, user_id_opaque text, policy_version text NOT NULL,
    classification text NOT NULL, data_region text NOT NULL, decision text NOT NULL, disposition text NOT NULL,
    provider_id text, model_id text, finding_categories_json jsonb NOT NULL DEFAULT '[]'::jsonb,
    payload_bytes integer NOT NULL DEFAULT 0, error_code text, created_at text NOT NULL,
    CONSTRAINT ai_security_events_classification_check CHECK ((classification = ANY (ARRAY['PUBLIC'::text, 'INTERNAL'::text, 'CONFIDENTIAL'::text, 'SECRET'::text]))),
    CONSTRAINT ai_security_events_decision_check CHECK ((decision = ANY (ARRAY['ALLOW'::text, 'MINIMIZE'::text, 'TOKENIZE'::text, 'BLOCK'::text]))),
    CONSTRAINT ai_security_events_disposition_check CHECK ((disposition = ANY (ARRAY['prepared'::text, 'blocked'::text, 'sent'::text, 'failed'::text]))),
    CONSTRAINT ai_security_events_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS ai_security_incidents (
    id text NOT NULL, tenant_id text NOT NULL, task_id text, request_id text, incident_type text NOT NULL,
    severity text NOT NULL DEFAULT 'high'::text, category text NOT NULL, evidence_json text NOT NULL DEFAULT '{}'::text,
    "status" text NOT NULL DEFAULT 'open'::text, created_at text NOT NULL, resolved_at text, resolved_by text,
    CONSTRAINT ai_security_incidents_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS ai_security_policies (
    id text NOT NULL, tenant_id text NOT NULL, version integer NOT NULL DEFAULT 1,
    "status" text NOT NULL DEFAULT 'active'::text, external_ai_enabled integer NOT NULL DEFAULT 0,
    default_action text NOT NULL DEFAULT 'BLOCK'::text, rules_json text NOT NULL DEFAULT '{}'::text,
    provider_allowlist_json text NOT NULL DEFAULT '["deepseek"]'::text, approved_by text, created_at text NOT NULL,
    updated_at text NOT NULL, CONSTRAINT ai_security_policies_pkey PRIMARY KEY (id),
    CONSTRAINT ai_security_policies_tenant_id_version_key UNIQUE (tenant_id, version)
);
CREATE TABLE IF NOT EXISTS ai_security_scope_policies (
    id text NOT NULL, tenant_id text NOT NULL, scope_type text NOT NULL, scope_id text NOT NULL,
    document_scope_json jsonb NOT NULL DEFAULT '{}'::jsonb, user_roles_json jsonb NOT NULL DEFAULT '[]'::jsonb,
    provider_allowlist_json jsonb NOT NULL DEFAULT '[]'::jsonb,
    allowed_classifications_json jsonb NOT NULL DEFAULT '["PUBLIC", "INTERNAL"]'::jsonb,
    "status" text NOT NULL DEFAULT 'active'::text, policy_version text NOT NULL, created_by text NOT NULL,
    created_at text NOT NULL, updated_at text NOT NULL, CONSTRAINT ai_security_scope_policies_pkey PRIMARY KEY (id),
    CONSTRAINT ai_security_scope_policies_tenant_id_scope_type_scope_id_key UNIQUE (tenant_id, scope_type, scope_id)
);
CREATE TABLE IF NOT EXISTS ai_shadow_observation (
    id text NOT NULL, tenant_id text NOT NULL, experiment_run_id text, component text NOT NULL,
    request_id_hash text NOT NULL, baseline_ranked_ids jsonb NOT NULL DEFAULT '[]'::jsonb,
    candidate_ranked_ids jsonb NOT NULL DEFAULT '[]'::jsonb, metrics_json jsonb NOT NULL DEFAULT '{}'::jsonb,
    baseline_latency_ms integer, candidate_latency_ms integer, "status" text NOT NULL DEFAULT 'observed'::text,
    reason_code text, retention_days integer NOT NULL DEFAULT 60, observed_at timestamp with time zone NOT NULL,
    expires_at timestamp with time zone NOT NULL, created_by text NOT NULL,
    CONSTRAINT ai_shadow_observation_baseline_latency_ms_check CHECK (((baseline_latency_ms IS NULL) OR (baseline_latency_ms >= 0))),
    CONSTRAINT ai_shadow_observation_candidate_latency_ms_check CHECK (((candidate_latency_ms IS NULL) OR (candidate_latency_ms >= 0))),
    CONSTRAINT ai_shadow_observation_check CHECK ((expires_at > observed_at)),
    CONSTRAINT ai_shadow_observation_retention_days_check CHECK (((retention_days >= 30) AND (retention_days <= 90))),
    CONSTRAINT ai_shadow_observation_status_check CHECK ((status = ANY (ARRAY['observed'::text, 'timeout'::text, 'degraded'::text, 'failed'::text]))),
    CONSTRAINT ai_shadow_observation_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS ai_tasks (
    id text NOT NULL, conversation_id text, tenant_id text NOT NULL, user_id_opaque text NOT NULL, scene text NOT NULL,
    state text NOT NULL DEFAULT 'queued'::text, max_steps integer NOT NULL DEFAULT 8,
    max_tool_calls integer NOT NULL DEFAULT 12, deadline_at text, cancel_requested integer NOT NULL DEFAULT 0,
    started_at text, finished_at text, error_code text, created_at text NOT NULL,
    current_steps integer NOT NULL DEFAULT 0, current_tool_calls integer NOT NULL DEFAULT 0, execution_token text,
    version integer NOT NULL DEFAULT 0, updated_at text, cancel_requested_at text,
    CONSTRAINT ai_tasks_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS ai_tenant_security_controls (
    id text NOT NULL, tenant_id text NOT NULL, kill_switch integer NOT NULL DEFAULT 0, reason text, changed_by text,
    changed_at text NOT NULL, CONSTRAINT ai_tenant_security_controls_pkey PRIMARY KEY (id),
    CONSTRAINT ai_tenant_security_controls_tenant_id_key UNIQUE (tenant_id)
);
CREATE TABLE IF NOT EXISTS ai_tool (
    id text NOT NULL, name text NOT NULL, display_name text NOT NULL, description text NOT NULL, category text NOT NULL,
    risk_level text NOT NULL DEFAULT 'R0'::text, input_schema text DEFAULT '{}'::text, permission_code text,
    enabled integer DEFAULT 1, require_confirmation integer DEFAULT 0, require_approval integer DEFAULT 0,
    created_at text NOT NULL, updated_at text NOT NULL, CONSTRAINT ai_tool_pkey PRIMARY KEY (id),
    CONSTRAINT ai_tool_name_key UNIQUE (name)
);
CREATE TABLE IF NOT EXISTS ai_tool_calls (
    id text NOT NULL, task_id text NOT NULL, step_no integer NOT NULL, tool_name text NOT NULL,
    input_schema_version text NOT NULL DEFAULT 'nxa.tool.v1'::text, input_safe_json text NOT NULL DEFAULT '{}'::text,
    result_safe_json text NOT NULL DEFAULT '{}'::text, "source" text, freshness text, "status" text NOT NULL,
    policy_decision text NOT NULL, created_at text NOT NULL, tenant_id text NOT NULL DEFAULT 'tenant-default'::text,
    user_id_opaque text, CONSTRAINT ai_tool_calls_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS ai_uat_case_signoff_events (
    id text NOT NULL, tenant_id text NOT NULL, campaign_id text NOT NULL, case_id text NOT NULL,
    previous_status text NOT NULL DEFAULT 'pending'::text, new_status text NOT NULL,
    reviewer_id text NOT NULL DEFAULT ''::text, reviewer_name text NOT NULL DEFAULT ''::text,
    comment text NOT NULL DEFAULT ''::text, evidence_ref text NOT NULL DEFAULT ''::text, created_at text NOT NULL,
    CONSTRAINT ai_uat_case_signoff_events_new_status_check CHECK ((new_status = ANY (ARRAY['pending'::text, 'approved'::text, 'partial'::text, 'rejected'::text]))),
    CONSTRAINT ai_uat_case_signoff_events_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS ai_uat_case_signoffs (
    id text NOT NULL, tenant_id text NOT NULL, campaign_id text NOT NULL, case_id text NOT NULL,
    "status" text NOT NULL DEFAULT 'pending'::text, reviewer_id text NOT NULL DEFAULT ''::text,
    reviewer_name text NOT NULL DEFAULT ''::text, comment text NOT NULL DEFAULT ''::text,
    evidence_ref text NOT NULL DEFAULT ''::text, signed_at text, created_at text NOT NULL, updated_at text NOT NULL,
    CONSTRAINT ai_uat_case_signoffs_status_check CHECK ((status = ANY (ARRAY['pending'::text, 'approved'::text, 'partial'::text, 'rejected'::text]))),
    CONSTRAINT ai_uat_case_signoffs_pkey PRIMARY KEY (id),
    CONSTRAINT ai_uat_case_signoffs_tenant_id_campaign_id_case_id_key UNIQUE (tenant_id, campaign_id, case_id)
);
CREATE TABLE IF NOT EXISTS ai_usage_daily (
    id text NOT NULL, date text NOT NULL, provider_id text NOT NULL, model_id text NOT NULL, scene text NOT NULL,
    requests integer DEFAULT 0, input_tokens integer DEFAULT 0, output_tokens integer DEFAULT 0,
    estimated_cost real DEFAULT 0.0, success_count integer DEFAULT 0, error_count integer DEFAULT 0,
    avg_latency real DEFAULT 0.0, created_at text NOT NULL, CONSTRAINT ai_usage_daily_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS ai_user_model_preference (
    id text NOT NULL, tenant_id text NOT NULL, user_id_opaque text NOT NULL, model_id text NOT NULL,
    enabled integer NOT NULL DEFAULT 1, updated_at text NOT NULL,
    CONSTRAINT ai_user_model_preference_pkey PRIMARY KEY (id),
    CONSTRAINT ai_user_model_preference_tenant_id_user_id_opaque_key UNIQUE (tenant_id, user_id_opaque)
);
CREATE TABLE IF NOT EXISTS alarms (
    id text NOT NULL, device_id text, severity text NOT NULL, "source" text NOT NULL, alarm_type text NOT NULL,
    alarm_time text NOT NULL, clear_time text, "status" text NOT NULL, CONSTRAINT alarms_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS alert_activity (
    id text NOT NULL, alert_id text NOT NULL, event_type text NOT NULL, actor_id text, from_state text, to_state text,
    note text, metadata_json text NOT NULL DEFAULT '{}'::text, created_at text NOT NULL,
    CONSTRAINT alert_activity_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS alert_correlations (
    id text NOT NULL, alert_id text NOT NULL, root_alert_id text, correlation_type text NOT NULL,
    confidence real NOT NULL DEFAULT 0, evidence_json text NOT NULL DEFAULT '[]'::text, created_at text NOT NULL,
    CONSTRAINT alert_correlations_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS alert_delivery_attempts (
    id text NOT NULL, delivery_id text NOT NULL, alert_id text, tenant_id text NOT NULL DEFAULT 'tenant-default'::text,
    channel text NOT NULL, event_kind text NOT NULL DEFAULT 'active'::text, attempt_no integer NOT NULL DEFAULT 1,
    "status" text NOT NULL DEFAULT 'sending'::text, error_code text NOT NULL DEFAULT ''::text,
    error_summary text NOT NULL DEFAULT ''::text, provider_class text NOT NULL DEFAULT ''::text,
    recipient_count integer NOT NULL DEFAULT 0, started_at timestamp with time zone NOT NULL DEFAULT clock_timestamp(),
    finished_at timestamp with time zone, created_at timestamp with time zone NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT alert_delivery_attempts_attempt_no_check CHECK ((attempt_no > 0)),
    CONSTRAINT alert_delivery_attempts_status_check CHECK ((status = ANY (ARRAY['queued'::text, 'sending'::text, 'retrying'::text, 'succeeded'::text, 'failed'::text, 'skipped'::text]))),
    CONSTRAINT alert_delivery_attempts_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS alert_delivery_outbox (
    id text NOT NULL, delivery_key text NOT NULL, channel text NOT NULL, payload jsonb NOT NULL DEFAULT '{}'::jsonb,
    "status" text NOT NULL DEFAULT 'pending'::text, attempts integer NOT NULL DEFAULT 0,
    max_attempts integer NOT NULL DEFAULT 8, available_at timestamp with time zone NOT NULL DEFAULT clock_timestamp(),
    lease_owner text NOT NULL DEFAULT ''::text, lease_until timestamp with time zone,
    last_error text NOT NULL DEFAULT ''::text, dispatch_generation bigint NOT NULL DEFAULT 1,
    published_generation bigint NOT NULL DEFAULT 0, priority text NOT NULL DEFAULT 'normal'::text,
    publish_attempts integer NOT NULL DEFAULT 0, publish_redrive_count integer NOT NULL DEFAULT 0,
    publish_available_at timestamp with time zone NOT NULL DEFAULT clock_timestamp(),
    publish_lease_owner text NOT NULL DEFAULT ''::text, publish_lease_until timestamp with time zone,
    published_at timestamp with time zone, publish_last_error text NOT NULL DEFAULT ''::text,
    created_at timestamp with time zone NOT NULL DEFAULT clock_timestamp(),
    updated_at timestamp with time zone NOT NULL DEFAULT clock_timestamp(), completed_at timestamp with time zone,
    alert_id text, tenant_id text NOT NULL DEFAULT 'tenant-default'::text,
    event_kind text NOT NULL DEFAULT 'active'::text, destination_key text NOT NULL DEFAULT ''::text,
    CONSTRAINT alert_delivery_outbox_attempts_check CHECK ((attempts >= 0)),
    CONSTRAINT alert_delivery_outbox_channel_check CHECK ((channel = ANY (ARRAY['workspace'::text, 'feishu'::text, 'dingtalk'::text, 'wechat'::text, 'email'::text, 'global_webhook'::text, 'grafana_feishu'::text]))),
    CONSTRAINT alert_delivery_outbox_max_attempts_check CHECK ((max_attempts > 0)),
    CONSTRAINT alert_delivery_outbox_priority_check CHECK ((priority = ANY (ARRAY['critical'::text, 'normal'::text]))),
    CONSTRAINT alert_delivery_outbox_publish_attempts_check CHECK ((publish_attempts >= 0)),
    CONSTRAINT alert_delivery_outbox_publish_redrive_count_check CHECK ((publish_redrive_count >= 0)),
    CONSTRAINT alert_delivery_outbox_status_check CHECK ((status = ANY (ARRAY['pending'::text, 'processing'::text, 'succeeded'::text, 'failed'::text]))),
    CONSTRAINT alert_delivery_outbox_pkey PRIMARY KEY (id),
    CONSTRAINT alert_delivery_outbox_delivery_key_key UNIQUE (delivery_key)
);
CREATE TABLE IF NOT EXISTS alert_dry_runs (
    id text NOT NULL, rule_id text, tenant_id text NOT NULL, input_summary_json text NOT NULL DEFAULT '{}'::text,
    result_json text NOT NULL DEFAULT '{}'::text, created_by text, created_at text NOT NULL,
    CONSTRAINT alert_dry_runs_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS alert_events (
    id text NOT NULL, dedupe_key text NOT NULL, "source" text NOT NULL, severity text NOT NULL, title text NOT NULL,
    message text NOT NULL, device_id text, interface_name text, created_at text NOT NULL, resolved_at text,
    workflow_status text NOT NULL DEFAULT 'open'::text, assignee text, ack_by text, ack_at text,
    note text DEFAULT ''::text, updated_at text, pending_since text, recovery_since text, resolve_type text,
    flap_count integer DEFAULT 0, is_suppressed integer DEFAULT 0, suppression_type text, suppressed_by_alert_id text,
    root_alert_id text, correlation_id text, correlation_confidence real DEFAULT 0, storm_id text,
    suggested_severity text, impact_score real DEFAULT 0, rule_version integer,
    CONSTRAINT alert_events_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS alert_maintenance_windows (
    id text NOT NULL, name text NOT NULL, target_ip text NOT NULL, target_ips_json text DEFAULT '[]'::text,
    selection_mode text DEFAULT 'resources'::text, condition_logic text DEFAULT 'all'::text,
    match_conditions_json text DEFAULT '[]'::text, title_pattern text DEFAULT ''::text,
    message_pattern text DEFAULT ''::text, starts_at text NOT NULL, ends_at text NOT NULL,
    notify_user_ids text DEFAULT '[]'::text, reason text DEFAULT ''::text,
    "status" text NOT NULL DEFAULT 'scheduled'::text, created_by text DEFAULT 'system'::text, created_at text NOT NULL,
    updated_at text NOT NULL, last_match_count integer DEFAULT 0,
    CONSTRAINT alert_maintenance_windows_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS alert_rule_history (
    id text NOT NULL, settings_id text NOT NULL DEFAULT 'default'::text, snapshot_json text NOT NULL,
    changed_by text DEFAULT 'system'::text, created_at text NOT NULL, rule_id text,
    tenant_id text NOT NULL DEFAULT 'tenant-default'::text, CONSTRAINT alert_rule_history_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS alert_rule_settings (
    id text NOT NULL, interface_down_enabled integer DEFAULT 1, interface_util_threshold real DEFAULT 85,
    cpu_threshold real DEFAULT 90, memory_threshold real DEFAULT 90, aggregation_mode text DEFAULT 'dedupe_key'::text,
    notification_repeat_window_seconds integer DEFAULT 120, notify_on_active integer DEFAULT 1,
    notify_on_recovery integer DEFAULT 1, notify_on_reopen_after_maintenance integer DEFAULT 1,
    updated_by text DEFAULT 'system'::text, updated_at text NOT NULL,
    CONSTRAINT alert_rule_settings_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS alert_rule_states (
    id text NOT NULL, rule_id text NOT NULL, target_key text NOT NULL, state text NOT NULL DEFAULT 'OK'::text,
    pending_since text, recovery_since text, breach_count integer NOT NULL DEFAULT 0,
    recovery_count integer NOT NULL DEFAULT 0, flap_count integer NOT NULL DEFAULT 0, last_value real, last_status text,
    last_transition_at text, updated_at text NOT NULL, CONSTRAINT alert_rule_states_pkey PRIMARY KEY (id),
    CONSTRAINT alert_rule_states_rule_id_target_key_key UNIQUE (rule_id, target_key)
);
CREATE TABLE IF NOT EXISTS alert_rule_versions (
    id text NOT NULL, rule_id text NOT NULL, version integer NOT NULL, config_json text NOT NULL,
    checksum text NOT NULL, change_type text NOT NULL, changed_by text, created_at text NOT NULL,
    CONSTRAINT alert_rule_versions_pkey PRIMARY KEY (id),
    CONSTRAINT alert_rule_versions_rule_id_version_key UNIQUE (rule_id, version)
);
CREATE TABLE IF NOT EXISTS alert_rules (
    id text NOT NULL, name text NOT NULL, metric_type text NOT NULL, scope_type text NOT NULL DEFAULT 'global'::text,
    scope_match_mode text NOT NULL DEFAULT 'exact'::text, scope_value text DEFAULT ''::text,
    severity text NOT NULL DEFAULT 'major'::text, threshold real, enabled integer DEFAULT 1,
    aggregation_mode text DEFAULT 'dedupe_key'::text, notification_repeat_window_seconds integer DEFAULT 120,
    notify_on_active integer DEFAULT 1, notify_on_recovery integer DEFAULT 1,
    notify_on_reopen_after_maintenance integer DEFAULT 1, created_by text DEFAULT 'system'::text,
    created_at text NOT NULL, updated_by text DEFAULT 'system'::text, updated_at text NOT NULL,
    for_duration_seconds integer DEFAULT 0, notification_channels_json jsonb NOT NULL DEFAULT '["workspace"]'::jsonb,
    tenant_id text NOT NULL DEFAULT 'tenant-default'::text,
    notification_group_names_json jsonb NOT NULL DEFAULT '[]'::jsonb, CONSTRAINT alert_rules_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS alert_silences (
    id text NOT NULL, tenant_id text NOT NULL, scope_json text NOT NULL DEFAULT '{}'::text, reason text NOT NULL,
    starts_at text NOT NULL, ends_at text NOT NULL, created_by text NOT NULL,
    "status" text NOT NULL DEFAULT 'active'::text, created_at text NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT alert_silences_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS alert_storms (
    id text NOT NULL, tenant_id text NOT NULL, fingerprint text NOT NULL, window_start text NOT NULL, window_end text,
    alert_count integer NOT NULL DEFAULT 0, site_count integer NOT NULL DEFAULT 0,
    type_count integer NOT NULL DEFAULT 0, "status" text NOT NULL DEFAULT 'open'::text,
    metadata_json text NOT NULL DEFAULT '{}'::text, CONSTRAINT alert_storms_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS arp_cache (
    target_ip text NOT NULL, mac text NOT NULL, vlan_id integer, arp_source text NOT NULL DEFAULT '{}'::text,
    cached_at text NOT NULL, expires_at real NOT NULL, source_device_id text DEFAULT ''::text,
    CONSTRAINT arp_cache_pkey PRIMARY KEY (target_ip)
);
CREATE TABLE IF NOT EXISTS arp_table (
    id text NOT NULL, device_id text NOT NULL, ip_address text NOT NULL, mac_address text NOT NULL,
    interface_name text DEFAULT ''::text, vlan_id integer, last_updated text NOT NULL,
    CONSTRAINT arp_table_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS asset_chassis_members (
    asset_id text NOT NULL, entity_index integer NOT NULL, serial_number text NOT NULL DEFAULT ''::text,
    entity_name text NOT NULL DEFAULT ''::text, entity_description text NOT NULL DEFAULT ''::text,
    model text NOT NULL DEFAULT ''::text, collected_at timestamp with time zone NOT NULL,
    CONSTRAINT ck_asset_chassis_members_entity_index_positive CHECK ((entity_index > 0)),
    CONSTRAINT asset_chassis_members_pkey PRIMARY KEY (asset_id, entity_index)
);
CREATE TABLE IF NOT EXISTS asset_remote_desktop_profiles (
    id text NOT NULL, asset_id text NOT NULL, protocol text NOT NULL, profile_name text NOT NULL DEFAULT ''::text,
    enabled boolean NOT NULL DEFAULT true, port integer NOT NULL, normal_credential_id text, admin_credential_id text,
    rdp_domain text NOT NULL DEFAULT ''::text, rdp_security_mode text NOT NULL DEFAULT 'nla'::text,
    clipboard_enabled boolean NOT NULL DEFAULT false, created_at timestamp with time zone NOT NULL DEFAULT now(),
    updated_at timestamp with time zone NOT NULL DEFAULT now(), rdp_cert_fingerprint text NOT NULL DEFAULT ''::text,
    target_host text NOT NULL DEFAULT ''::text,
    CONSTRAINT asset_remote_desktop_profiles_port_check CHECK (((port >= 1) AND (port <= 65535))),
    CONSTRAINT asset_remote_desktop_profiles_protocol_check CHECK ((protocol = ANY (ARRAY['rdp'::text, 'vnc'::text]))),
    CONSTRAINT asset_remote_desktop_profiles_rdp_security_check CHECK ((rdp_security_mode = ANY (ARRAY['any'::text, 'nla'::text, 'tls'::text, 'rdp'::text]))),
    CONSTRAINT asset_remote_desktop_profiles_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS asset_ssh_access_profiles (
    id text NOT NULL, asset_id text NOT NULL, profile_name text NOT NULL DEFAULT ''::text,
    target_host text NOT NULL DEFAULT ''::text, enabled boolean NOT NULL DEFAULT true, port integer NOT NULL,
    created_at timestamp with time zone NOT NULL DEFAULT now(),
    updated_at timestamp with time zone NOT NULL DEFAULT now(),
    CONSTRAINT asset_ssh_access_profiles_port_check CHECK (((port >= 1) AND (port <= 65535))),
    CONSTRAINT asset_ssh_access_profiles_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS asset_stack_members (
    id text NOT NULL, asset_id text NOT NULL, member_number integer NOT NULL,
    physical_asset_tag text NOT NULL DEFAULT ''::text, serial_number text NOT NULL DEFAULT ''::text,
    model text NOT NULL DEFAULT ''::text, rack_id text, rack_name text NOT NULL DEFAULT ''::text, u_start integer,
    u_height integer NOT NULL DEFAULT 1, "status" text NOT NULL DEFAULT 'active'::text, entity_index integer,
    last_reconciled_at timestamp with time zone, reconciliation_status text NOT NULL DEFAULT 'unverified'::text,
    replaced_by_id text, retired_at timestamp with time zone, notes text NOT NULL DEFAULT ''::text,
    tenant_id text NOT NULL DEFAULT 'tenant-default'::text,
    created_at timestamp with time zone NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at timestamp with time zone NOT NULL DEFAULT CURRENT_TIMESTAMP, role text NOT NULL DEFAULT 'unknown'::text,
    presence_status text NOT NULL DEFAULT 'unknown'::text, identity_status text NOT NULL DEFAULT 'confirmed'::text,
    "source" text NOT NULL DEFAULT 'manual'::text, observed_serial_number text NOT NULL DEFAULT ''::text,
    last_seen_at timestamp with time zone, evidence_json text NOT NULL DEFAULT '{}'::text,
    CONSTRAINT asset_stack_members_member_number_check CHECK ((member_number >= 1)),
    CONSTRAINT asset_stack_members_reconciliation_status_check CHECK ((reconciliation_status = ANY (ARRAY['unverified'::text, 'matched'::text, 'missing_in_snmp'::text, 'sn_mismatch'::text]))),
    CONSTRAINT asset_stack_members_status_check CHECK ((status = ANY (ARRAY['active'::text, 'replaced'::text, 'retired'::text]))),
    CONSTRAINT asset_stack_members_u_height_check CHECK ((u_height >= 1)),
    CONSTRAINT asset_stack_members_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS asset_web_access_profiles (
    id text NOT NULL, asset_id text NOT NULL, profile_name text NOT NULL DEFAULT 'Web management'::text,
    scheme text NOT NULL DEFAULT 'https'::text, port integer NOT NULL DEFAULT 443, path text NOT NULL DEFAULT '/'::text,
    enabled integer NOT NULL DEFAULT 1, credential_mode text NOT NULL DEFAULT 'inherit_asset'::text,
    normal_username text NOT NULL DEFAULT ''::text, normal_password text NOT NULL DEFAULT ''::text,
    admin_username text NOT NULL DEFAULT ''::text, admin_password text NOT NULL DEFAULT ''::text,
    credential_id text NOT NULL DEFAULT ''::text, admin_credential_id text NOT NULL DEFAULT ''::text,
    created_at text NOT NULL, updated_at text NOT NULL, target_host text NOT NULL DEFAULT ''::text,
    CONSTRAINT asset_web_access_profiles_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS audit_events (
    id text NOT NULL, event_type text NOT NULL, category text NOT NULL, severity text NOT NULL, "status" text NOT NULL,
    actor_id text, actor_username text, actor_role text, source_ip text, target_type text, target_id text,
    target_name text, device_id text, job_id text, execution_id text, snapshot_id text, summary text NOT NULL,
    details_json text DEFAULT '{}'::text, created_at text NOT NULL, request_id text DEFAULT ''::text,
    before_json text DEFAULT '{}'::text, after_json text DEFAULT '{}'::text,
    CONSTRAINT audit_events_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS bgp_route_table (
    id text NOT NULL, device_id text NOT NULL, vrf_name text NOT NULL DEFAULT 'default'::text,
    prefix text DEFAULT ''::text, next_hop text DEFAULT ''::text, metric integer DEFAULT 0,
    loc_pref integer DEFAULT 100, weight integer DEFAULT 0, as_path text DEFAULT ''::text, local_as integer DEFAULT 0,
    is_best integer DEFAULT 0, is_active integer DEFAULT 0, last_updated text NOT NULL,
    CONSTRAINT bgp_route_table_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS capacity_snapshots (
    id text NOT NULL, device_id text NOT NULL, hostname text DEFAULT ''::text, interface_name text DEFAULT ''::text,
    snapshot_date text NOT NULL, avg_in_util real DEFAULT 0, avg_out_util real DEFAULT 0, peak_in_util real DEFAULT 0,
    peak_out_util real DEFAULT 0, bandwidth_mbps real DEFAULT 0, cpu_avg real DEFAULT 0, memory_avg real DEFAULT 0,
    created_at text NOT NULL, CONSTRAINT capacity_snapshots_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS change_order_bookmarks (
    id text NOT NULL, user_id text NOT NULL, order_id text NOT NULL, created_at text NOT NULL,
    CONSTRAINT change_order_bookmarks_pkey PRIMARY KEY (id),
    CONSTRAINT change_order_bookmarks_user_id_order_id_key UNIQUE (user_id, order_id)
);
CREATE TABLE IF NOT EXISTS change_order_control_sheet_attachments (
    id text NOT NULL, order_id text NOT NULL, file_path text NOT NULL, file_name text NOT NULL,
    file_size integer DEFAULT 0, created_at text NOT NULL,
    CONSTRAINT change_order_control_sheet_attachments_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS change_order_templates (
    id text NOT NULL, name text NOT NULL, description text DEFAULT ''::text,
    order_type text NOT NULL DEFAULT 'config_change'::text, priority text NOT NULL DEFAULT 'medium'::text,
    target_devices_json text DEFAULT '[]'::text, commands_json text DEFAULT '[]'::text,
    rollback_plan text DEFAULT ''::text, risk_level text DEFAULT 'low'::text, creator_id text NOT NULL,
    creator_username text NOT NULL, source_order_id text DEFAULT ''::text, created_at text NOT NULL,
    updated_at text NOT NULL, CONSTRAINT change_order_templates_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS change_orders (
    id text NOT NULL, order_number text NOT NULL, title text NOT NULL, description text DEFAULT ''::text,
    order_type text NOT NULL DEFAULT 'config_change'::text, priority text NOT NULL DEFAULT 'medium'::text,
    "status" text NOT NULL DEFAULT 'draft'::text, requester_id text DEFAULT ''::text,
    requester_username text DEFAULT ''::text, approver_id text DEFAULT ''::text,
    approver_username text DEFAULT ''::text, target_devices_json text DEFAULT '[]'::text,
    commands_json text DEFAULT '[]'::text, rollback_plan text DEFAULT ''::text, risk_level text DEFAULT 'low'::text,
    scheduled_start text DEFAULT ''::text, scheduled_end text DEFAULT ''::text,
    authorization_exempt integer NOT NULL DEFAULT 0, actual_start text DEFAULT ''::text,
    actual_end text DEFAULT ''::text, result_summary text DEFAULT ''::text, result_detail_json text DEFAULT '{}'::text,
    approval_token text DEFAULT ''::text, rejected_reason text DEFAULT ''::text, created_at text NOT NULL,
    updated_at text NOT NULL, initial_reviewer_id text DEFAULT ''::text,
    initial_reviewer_username text DEFAULT ''::text, final_approver_id text DEFAULT ''::text,
    final_approver_username text DEFAULT ''::text, assigned_initial_reviewer_id text DEFAULT ''::text,
    assigned_initial_reviewer_username text DEFAULT ''::text, assigned_final_approver_id text DEFAULT ''::text,
    assigned_final_approver_username text DEFAULT ''::text, command_template_json text DEFAULT '{}'::text,
    control_sheet_json text DEFAULT '{}'::text, incident_id text, tenant_id text NOT NULL DEFAULT ''::text,
    emergency_reason text NOT NULL DEFAULT ''::text, emergency_review_owner_id text NOT NULL DEFAULT ''::text,
    emergency_review_due_at timestamp with time zone, emergency_review_status text NOT NULL DEFAULT ''::text,
    emergency_reviewed_by_id text NOT NULL DEFAULT ''::text, emergency_reviewed_by text NOT NULL DEFAULT ''::text,
    emergency_reviewed_at timestamp with time zone, emergency_review_note text NOT NULL DEFAULT ''::text,
    CONSTRAINT ck_change_orders_emergency_review_status CHECK ((emergency_review_status = ANY (ARRAY[''::text, 'pending'::text, 'accepted'::text, 'follow_up_required'::text]))),
    CONSTRAINT change_orders_pkey PRIMARY KEY (id), CONSTRAINT change_orders_order_number_key UNIQUE (order_number)
);
CREATE TABLE IF NOT EXISTS cmdb_collection_snapshots (
    device_id text NOT NULL, domain text NOT NULL, attempt_generation bigint NOT NULL DEFAULT 0,
    successful_generation bigint NOT NULL DEFAULT 0, attempt_status text NOT NULL DEFAULT 'never'::text,
    run_id text NOT NULL DEFAULT ''::text, last_attempt_at text, last_success_at text, observed_at text,
    transport text NOT NULL DEFAULT ''::text, record_count integer NOT NULL DEFAULT 0,
    failure_code text NOT NULL DEFAULT ''::text, metadata_json text NOT NULL DEFAULT '{}'::text,
    CONSTRAINT cmdb_collection_snapshots_attempt_generation_check CHECK ((attempt_generation >= 0)),
    CONSTRAINT cmdb_collection_snapshots_record_count_check CHECK ((record_count >= 0)),
    CONSTRAINT cmdb_collection_snapshots_successful_generation_check CHECK ((successful_generation >= 0)),
    CONSTRAINT cmdb_collection_snapshots_pkey PRIMARY KEY (device_id, domain)
);
CREATE TABLE IF NOT EXISTS cmdb_device_interface_address_observations (
    device_id text NOT NULL, normalized_interface_name text NOT NULL, interface_name text NOT NULL,
    context_source text NOT NULL, context_type text NOT NULL, local_context_key text NOT NULL DEFAULT ''::text,
    local_context_name text NOT NULL DEFAULT ''::text, ip_address inet NOT NULL, ip_prefix_length smallint NOT NULL,
    generation bigint NOT NULL, observed_at timestamp with time zone NOT NULL, run_id text NOT NULL DEFAULT ''::text,
    metadata_json jsonb NOT NULL DEFAULT '{}'::jsonb,
    CONSTRAINT cmdb_device_interface_address_o_normalized_interface_name_check CHECK ((normalized_interface_name <> ''::text)),
    CONSTRAINT cmdb_device_interface_address_observatio_ip_prefix_length_check CHECK (((ip_prefix_length >= 0) AND (ip_prefix_length <= 128))),
    CONSTRAINT cmdb_device_interface_address_observations_context_source_check CHECK ((context_source = ANY (ARRAY['cli'::text, 'snmp'::text]))),
    CONSTRAINT cmdb_device_interface_address_observations_context_type_check CHECK ((context_type = ANY (ARRAY['vrf'::text, 'global'::text, 'unknown'::text]))),
    CONSTRAINT cmdb_device_interface_address_observations_generation_check CHECK ((generation > 0)),
    CONSTRAINT cmdb_interface_address_context_key_chk CHECK (((context_type = 'unknown'::text) OR ((context_type = ANY (ARRAY['vrf'::text, 'global'::text])) AND (btrim(local_context_key) <> ''::text)))),
    CONSTRAINT uq_cmdb_interface_address_observation_identity PRIMARY KEY (device_id, normalized_interface_name, context_source, context_type, local_context_key, ip_address, ip_prefix_length)
);
CREATE TABLE IF NOT EXISTS cmdb_device_interface_observations (
    device_id text NOT NULL, normalized_interface_name text NOT NULL, interface_name text NOT NULL,
    description text NOT NULL DEFAULT ''::text, admin_status text NOT NULL DEFAULT 'unknown'::text,
    oper_status text NOT NULL DEFAULT 'unknown'::text, ip_address text NOT NULL DEFAULT ''::text,
    ip_prefix_length smallint, interface_type text NOT NULL DEFAULT 'physical'::text, generation bigint NOT NULL,
    observed_at text NOT NULL, run_id text NOT NULL DEFAULT ''::text, metadata_json text NOT NULL DEFAULT '{}'::text,
    encap_vlan_id integer, duplex text DEFAULT ''::text,
    CONSTRAINT cmdb_device_interface_observati_normalized_interface_name_check CHECK ((normalized_interface_name <> ''::text)),
    CONSTRAINT cmdb_device_interface_observations_generation_check CHECK ((generation >= 0)),
    CONSTRAINT cmdb_device_interface_observations_ip_prefix_length_check CHECK (((ip_prefix_length IS NULL) OR ((ip_prefix_length >= 0) AND (ip_prefix_length <= 128)))),
    CONSTRAINT cmdb_device_interface_observations_pkey PRIMARY KEY (device_id, normalized_interface_name)
);
CREATE TABLE IF NOT EXISTS cmdb_device_vlan_observations (
    device_id text NOT NULL, vlan_id integer NOT NULL, site_id text NOT NULL DEFAULT ''::text,
    vlan_name text NOT NULL DEFAULT ''::text, vlan_status text NOT NULL DEFAULT ''::text,
    generation bigint NOT NULL DEFAULT 0, observed_at text, run_id text NOT NULL DEFAULT ''::text,
    CONSTRAINT cmdb_device_vlan_observations_generation_check CHECK ((generation >= 0)),
    CONSTRAINT cmdb_device_vlan_observations_vlan_id_check CHECK (((vlan_id >= 1) AND (vlan_id <= 4094))),
    CONSTRAINT cmdb_device_vlan_observations_pkey PRIMARY KEY (device_id, vlan_id)
);
CREATE TABLE IF NOT EXISTS cmdb_device_vlan_port_observations (
    device_id text NOT NULL, vlan_id integer NOT NULL, normalized_interface_name text NOT NULL,
    interface_name text NOT NULL, port_mode text NOT NULL DEFAULT 'unknown'::text,
    tagging text NOT NULL DEFAULT 'unknown'::text, generation bigint NOT NULL, observed_at text NOT NULL,
    run_id text NOT NULL DEFAULT ''::text, metadata_json text NOT NULL DEFAULT '{}'::text,
    CONSTRAINT cmdb_device_vlan_port_observati_normalized_interface_name_check CHECK ((normalized_interface_name <> ''::text)),
    CONSTRAINT cmdb_device_vlan_port_observations_generation_check CHECK ((generation >= 0)),
    CONSTRAINT cmdb_device_vlan_port_observations_port_mode_check CHECK ((port_mode = ANY (ARRAY['access'::text, 'trunk'::text, 'unknown'::text]))),
    CONSTRAINT cmdb_device_vlan_port_observations_tagging_check CHECK ((tagging = ANY (ARRAY['tagged'::text, 'untagged'::text, 'unknown'::text]))),
    CONSTRAINT cmdb_device_vlan_port_observations_vlan_id_check CHECK (((vlan_id >= 1) AND (vlan_id <= 4094))),
    CONSTRAINT cmdb_device_vlan_port_observations_pkey PRIMARY KEY (device_id, vlan_id, normalized_interface_name)
);
CREATE TABLE IF NOT EXISTS cmdb_read_versions (
    domain text NOT NULL, scope_key text NOT NULL DEFAULT ''::text, revision bigint NOT NULL DEFAULT 0,
    updated_at text NOT NULL, CONSTRAINT cmdb_read_versions_revision_check CHECK ((revision >= 0)),
    CONSTRAINT cmdb_read_versions_pkey PRIMARY KEY (domain, scope_key)
);
CREATE TABLE IF NOT EXISTS collector_sweep_state (
    collector text NOT NULL, cursor_position integer NOT NULL DEFAULT 0, last_run_id text DEFAULT ''::text,
    last_started_at text, last_completed_at text, last_eligible integer NOT NULL DEFAULT 0,
    last_selected integer NOT NULL DEFAULT 0, last_batch_size integer NOT NULL DEFAULT 0,
    last_successful integer NOT NULL DEFAULT 0, last_failed integer NOT NULL DEFAULT 0,
    last_collected integer NOT NULL DEFAULT 0, updated_at text NOT NULL,
    CONSTRAINT collector_sweep_state_pkey PRIMARY KEY (collector)
);
CREATE TABLE IF NOT EXISTS collector_task_queue (
    id text NOT NULL, collector text NOT NULL, device_id text NOT NULL, run_id text NOT NULL,
    "status" text NOT NULL DEFAULT 'pending'::text, priority integer NOT NULL DEFAULT 100, available_at text NOT NULL,
    lease_owner text DEFAULT ''::text, lease_until text, attempt integer NOT NULL DEFAULT 0,
    error_class text DEFAULT ''::text, error_message text DEFAULT ''::text, payload_json text DEFAULT '{}'::text,
    result_json text DEFAULT '{}'::text, created_at text NOT NULL, started_at text, completed_at text,
    updated_at text NOT NULL, CONSTRAINT collector_task_queue_pkey PRIMARY KEY (id),
    CONSTRAINT collector_task_queue_collector_device_id_key UNIQUE (collector, device_id)
);
CREATE TABLE IF NOT EXISTS collector_worker_slots (
    collector text NOT NULL, slot_id integer NOT NULL, task_id text, lease_owner text DEFAULT ''::text,
    lease_until text, updated_at text NOT NULL, CONSTRAINT collector_worker_slots_pkey PRIMARY KEY (collector, slot_id),
    CONSTRAINT collector_worker_slots_collector_task_id_key UNIQUE (collector, task_id)
);
CREATE TABLE IF NOT EXISTS compliance_findings (
    id text NOT NULL, fingerprint text NOT NULL, rule_id text NOT NULL, device_id text NOT NULL, run_id text,
    severity text NOT NULL, category text NOT NULL, title text NOT NULL, description text NOT NULL,
    "status" text NOT NULL DEFAULT 'open'::text, observed_value text DEFAULT ''::text, evidence text DEFAULT ''::text,
    remediation text DEFAULT ''::text, owner text DEFAULT ''::text, note text DEFAULT ''::text,
    first_seen_at text NOT NULL, last_seen_at text NOT NULL, resolved_at text,
    CONSTRAINT compliance_findings_pkey PRIMARY KEY (id),
    CONSTRAINT compliance_findings_fingerprint_key UNIQUE (fingerprint)
);
CREATE TABLE IF NOT EXISTS compliance_rules (
    id text NOT NULL, name text NOT NULL, description text NOT NULL, category text NOT NULL, severity text NOT NULL,
    platforms_json text DEFAULT '[]'::text, logic_json text DEFAULT '{}'::text, remediation text DEFAULT ''::text,
    reference text DEFAULT ''::text, enabled integer DEFAULT 1, is_builtin integer DEFAULT 0, created_at text,
    updated_at text, CONSTRAINT compliance_rules_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS compliance_runs (
    id text NOT NULL, initiated_by text DEFAULT 'admin'::text, scope_json text DEFAULT '[]'::text,
    "status" text DEFAULT 'pending'::text, started_at text NOT NULL, completed_at text,
    summary_json text DEFAULT '{}'::text, CONSTRAINT compliance_runs_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS config_approval_mfa_limits (
    approver_id text NOT NULL, window_started_at text NOT NULL, attempts integer NOT NULL DEFAULT 0,
    locked_until text NOT NULL DEFAULT ''::text, updated_at text NOT NULL,
    CONSTRAINT config_approval_mfa_limits_pkey PRIMARY KEY (approver_id)
);
CREATE TABLE IF NOT EXISTS config_approval_mfa_steps (
    approver_id text NOT NULL, time_step bigint NOT NULL, used_at text NOT NULL,
    CONSTRAINT config_approval_mfa_steps_pkey PRIMARY KEY (approver_id, time_step)
);
CREATE TABLE IF NOT EXISTS config_approval_requests (
    token_hash text NOT NULL, approval_type text NOT NULL, requester_id text NOT NULL, requester_username text NOT NULL,
    requester_tenant_id text NOT NULL DEFAULT ''::text, approver_id text NOT NULL, approver_username text NOT NULL,
    verification_method text NOT NULL, code_hash text NOT NULL DEFAULT ''::text,
    binding_hash text NOT NULL DEFAULT ''::text, config_reason text NOT NULL DEFAULT ''::text,
    device_hostname text NOT NULL DEFAULT ''::text, command_preview text NOT NULL DEFAULT ''::text,
    extra_fields_json text NOT NULL DEFAULT '{}'::text, "status" text NOT NULL DEFAULT 'pending'::text,
    attempts integer NOT NULL DEFAULT 0, created_at text NOT NULL, expires_at text NOT NULL,
    verified_at text NOT NULL DEFAULT ''::text, consumed_at text NOT NULL DEFAULT ''::text,
    CONSTRAINT config_approval_requests_status_check CHECK ((status = ANY (ARRAY['pending'::text, 'verified'::text, 'consumed'::text, 'expired'::text, 'revoked'::text]))),
    CONSTRAINT config_approval_requests_pkey PRIMARY KEY (token_hash)
);
CREATE TABLE IF NOT EXISTS config_backup_policies (
    id text NOT NULL, name text NOT NULL, description text NOT NULL DEFAULT ''::text,
    enabled integer NOT NULL DEFAULT 1, cron_expr text NOT NULL DEFAULT '0 2 * * *'::text,
    timezone text NOT NULL DEFAULT 'Asia/Shanghai'::text, priority integer NOT NULL DEFAULT 100,
    scope_json text NOT NULL DEFAULT '{}'::text, config_types_json text NOT NULL DEFAULT '["running"]'::text,
    change_only integer NOT NULL DEFAULT 1, retention_days integer NOT NULL DEFAULT 90,
    max_versions_per_device integer NOT NULL DEFAULT 30, concurrency integer NOT NULL DEFAULT 10,
    retry_count integer NOT NULL DEFAULT 1, timeout_seconds integer NOT NULL DEFAULT 30,
    collect_startup_config integer NOT NULL DEFAULT 0, tftp_enabled integer NOT NULL DEFAULT 0,
    tftp_server text NOT NULL DEFAULT ''::text, tftp_port integer NOT NULL DEFAULT 69,
    tftp_path_prefix text NOT NULL DEFAULT 'backups'::text, created_by text NOT NULL DEFAULT ''::text,
    updated_by text NOT NULL DEFAULT ''::text, created_at text NOT NULL, updated_at text NOT NULL,
    tftp_protocol text DEFAULT 'tftp'::text, tftp_username text DEFAULT ''::text, tftp_password text DEFAULT ''::text,
    CONSTRAINT config_backup_policies_pkey PRIMARY KEY (id), CONSTRAINT config_backup_policies_name_key UNIQUE (name)
);
CREATE TABLE IF NOT EXISTS config_backup_run_devices (
    id text NOT NULL, run_id text NOT NULL, device_id text, hostname text NOT NULL DEFAULT ''::text,
    ip_address text NOT NULL DEFAULT ''::text, platform text NOT NULL DEFAULT ''::text,
    "status" text NOT NULL DEFAULT 'pending'::text, reason text NOT NULL DEFAULT ''::text,
    detail text NOT NULL DEFAULT ''::text, snapshot_id text, started_at text NOT NULL, finished_at text,
    duration_ms integer, CONSTRAINT config_backup_run_devices_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS config_backup_runs (
    id text NOT NULL, trigger text NOT NULL DEFAULT 'scheduled'::text, author text NOT NULL DEFAULT 'system'::text,
    "status" text NOT NULL DEFAULT 'running'::text, started_at text NOT NULL, finished_at text,
    total_devices integer NOT NULL DEFAULT 0, success_count integer NOT NULL DEFAULT 0,
    failed_count integer NOT NULL DEFAULT 0, skipped_count integer NOT NULL DEFAULT 0,
    policy_snapshot text NOT NULL DEFAULT ''::text, error_message text NOT NULL DEFAULT ''::text,
    created_at text NOT NULL DEFAULT ''::text, policy_id text DEFAULT ''::text, tftp_status text DEFAULT 'none'::text,
    tftp_server text DEFAULT ''::text, tftp_log text DEFAULT ''::text, tftp_uploaded_count integer DEFAULT 0,
    CONSTRAINT config_backup_runs_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS config_backups (
    id text NOT NULL, device_id text, config_type text NOT NULL, backup_time text NOT NULL, file_path text NOT NULL,
    config_hash text, CONSTRAINT config_backups_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS config_baselines (
    id text NOT NULL, device_id text NOT NULL, config_type text NOT NULL DEFAULT 'running'::text,
    snapshot_id text NOT NULL, description text NOT NULL DEFAULT ''::text, set_by text NOT NULL DEFAULT ''::text,
    set_at text NOT NULL, CONSTRAINT config_baselines_pkey PRIMARY KEY (id),
    CONSTRAINT config_baselines_device_id_config_type_key UNIQUE (device_id, config_type)
);
CREATE TABLE IF NOT EXISTS config_change_validation_workflows (
    id text NOT NULL, change_order_id text NOT NULL DEFAULT ''::text, device_id text NOT NULL,
    before_snapshot_id text NOT NULL DEFAULT ''::text, expected_snapshot_id text NOT NULL DEFAULT ''::text,
    after_snapshot_id text NOT NULL DEFAULT ''::text, stage text NOT NULL DEFAULT 'precheck'::text,
    dry_run_result_json text NOT NULL DEFAULT '{}'::text, risk_summary_json text NOT NULL DEFAULT '{}'::text,
    precheck_result_json text NOT NULL DEFAULT '{}'::text, postcheck_result_json text NOT NULL DEFAULT '{}'::text,
    rollback_plan_json text NOT NULL DEFAULT '{}'::text, requires_mfa integer NOT NULL DEFAULT 1,
    approved_by text NOT NULL DEFAULT ''::text, executed_by text NOT NULL DEFAULT ''::text,
    "status" text NOT NULL DEFAULT 'draft'::text, created_at text NOT NULL, updated_at text NOT NULL,
    CONSTRAINT config_change_validation_workflows_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS config_compliance_rules (
    id text NOT NULL, name text NOT NULL, description text NOT NULL DEFAULT ''::text,
    scope_json text NOT NULL DEFAULT '{}'::text, rule_type text NOT NULL, pattern text NOT NULL,
    minimum_count integer NOT NULL DEFAULT 1, severity text NOT NULL DEFAULT 'medium'::text,
    remediation text NOT NULL DEFAULT ''::text, enabled integer NOT NULL DEFAULT 1,
    created_by text NOT NULL DEFAULT ''::text, created_at text NOT NULL, updated_at text NOT NULL,
    CONSTRAINT config_compliance_rules_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS config_compliance_scan_results (
    id text NOT NULL, device_id text NOT NULL, snapshot_id text NOT NULL, compliant_count integer NOT NULL DEFAULT 0,
    noncompliant_count integer NOT NULL DEFAULT 0, compliance_rate integer NOT NULL DEFAULT 0,
    findings_json text NOT NULL DEFAULT '[]'::text, "status" text NOT NULL DEFAULT 'completed'::text,
    created_by text NOT NULL DEFAULT ''::text, created_at text NOT NULL,
    CONSTRAINT config_compliance_scan_results_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS config_diff_cache (
    cache_key text NOT NULL, device_id text NOT NULL, snapshot_a_id text NOT NULL, snapshot_b_id text NOT NULL,
    diff_mode text NOT NULL DEFAULT 'normalized'::text, normalization_version text NOT NULL,
    parser_version text NOT NULL, risk_rule_version text NOT NULL, result_json text NOT NULL, created_at text NOT NULL,
    updated_at text NOT NULL, CONSTRAINT config_diff_cache_pkey PRIMARY KEY (cache_key)
);
CREATE TABLE IF NOT EXISTS config_diff_confirmations (
    id text NOT NULL, device_id text NOT NULL, snapshot_a_id text NOT NULL, snapshot_b_id text NOT NULL,
    "status" text NOT NULL DEFAULT 'confirmed'::text, note text NOT NULL DEFAULT ''::text,
    confirmed_by text NOT NULL DEFAULT ''::text, confirmed_at text NOT NULL,
    CONSTRAINT config_diff_confirmations_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS config_diff_reports (
    id text NOT NULL, device_id text NOT NULL, snapshot_a_id text NOT NULL, snapshot_b_id text NOT NULL,
    report_type text NOT NULL DEFAULT 'risk'::text, summary_json text NOT NULL DEFAULT '{}'::text,
    "status" text NOT NULL DEFAULT 'ready'::text, generated_by text NOT NULL DEFAULT ''::text,
    generated_at text NOT NULL, expires_at text NOT NULL DEFAULT ''::text,
    CONSTRAINT config_diff_reports_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS config_diff_risk_rules (
    id text NOT NULL, name text NOT NULL, object_type text NOT NULL DEFAULT '*'::text,
    vendors_json text NOT NULL DEFAULT '[]'::text, match_json text NOT NULL DEFAULT '{}'::text, severity text NOT NULL,
    message text NOT NULL, potential_impact text NOT NULL DEFAULT ''::text,
    requires_secondary_approval integer NOT NULL DEFAULT 0, requires_mfa integer NOT NULL DEFAULT 0,
    enabled integer NOT NULL DEFAULT 1, rule_version text NOT NULL DEFAULT 'risk-v1'::text, created_at text NOT NULL,
    updated_at text NOT NULL, CONSTRAINT config_diff_risk_rules_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS config_diff_source_links (
    id text NOT NULL, device_id text NOT NULL, snapshot_a_id text NOT NULL, snapshot_b_id text NOT NULL,
    source_type text NOT NULL, source_id text NOT NULL, source_label text NOT NULL DEFAULT ''::text,
    linked_by text NOT NULL DEFAULT ''::text, linked_at text NOT NULL,
    CONSTRAINT config_diff_source_links_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS config_drift_results (
    id text NOT NULL, device_id text NOT NULL, hostname text, baseline_snapshot_id text, current_snapshot_id text,
    drift_status text NOT NULL DEFAULT 'unknown'::text, added_lines integer DEFAULT 0, removed_lines integer DEFAULT 0,
    changed_lines integer DEFAULT 0, diff_summary text DEFAULT ''::text, checked_at text NOT NULL,
    baseline_source text DEFAULT 'previous'::text, diff_mode text DEFAULT 'normalized'::text,
    CONSTRAINT config_drift_results_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS config_golden_baselines (
    id text NOT NULL, name text NOT NULL, description text NOT NULL DEFAULT ''::text,
    scope_json text NOT NULL DEFAULT '{}'::text, source_type text NOT NULL DEFAULT 'snapshot'::text,
    snapshot_id text NOT NULL DEFAULT ''::text, template_id text NOT NULL DEFAULT ''::text,
    expected_config text NOT NULL DEFAULT ''::text, enabled integer NOT NULL DEFAULT 1,
    created_by text NOT NULL DEFAULT ''::text, created_at text NOT NULL, updated_at text NOT NULL,
    CONSTRAINT config_golden_baselines_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS config_search_audit (
    id text NOT NULL, actor_username text NOT NULL DEFAULT ''::text, query_text text NOT NULL,
    search_type text NOT NULL, search_scope text NOT NULL, filters_json text NOT NULL DEFAULT '{}'::text,
    result_count integer NOT NULL DEFAULT 0, duration_ms integer NOT NULL DEFAULT 0, created_at text NOT NULL,
    result_device_count integer NOT NULL DEFAULT 0, result_object_count integer NOT NULL DEFAULT 0,
    result_line_count integer NOT NULL DEFAULT 0, viewed_sensitive_content integer NOT NULL DEFAULT 0,
    exported integer NOT NULL DEFAULT 0, client_ip text NOT NULL DEFAULT ''::text,
    metadata_json text NOT NULL DEFAULT '{}'::text, CONSTRAINT config_search_audit_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS config_search_documents (
    snapshot_id text NOT NULL, device_id text NOT NULL, content_hash text NOT NULL DEFAULT ''::text,
    parser_version text NOT NULL DEFAULT 'ncm-search-v1'::text, line_count integer NOT NULL DEFAULT 0,
    object_count integer NOT NULL DEFAULT 0, index_status text NOT NULL DEFAULT 'ready'::text,
    error_text text NOT NULL DEFAULT ''::text, indexed_at text NOT NULL,
    CONSTRAINT config_search_documents_pkey PRIMARY KEY (snapshot_id)
);
CREATE TABLE IF NOT EXISTS config_search_index_jobs (
    id text NOT NULL, scope_type text NOT NULL DEFAULT 'all'::text, scope_value text NOT NULL DEFAULT ''::text,
    parser_version text NOT NULL, "status" text NOT NULL DEFAULT 'pending'::text,
    total_items integer NOT NULL DEFAULT 0, completed_items integer NOT NULL DEFAULT 0,
    failed_items integer NOT NULL DEFAULT 0, error_text text NOT NULL DEFAULT ''::text,
    requested_by text NOT NULL DEFAULT ''::text, created_at text NOT NULL, started_at text NOT NULL DEFAULT ''::text,
    completed_at text NOT NULL DEFAULT ''::text, CONSTRAINT config_search_index_jobs_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS config_search_objects (
    id text NOT NULL, snapshot_id text NOT NULL, device_id text NOT NULL, vendor text NOT NULL DEFAULT ''::text,
    object_type text NOT NULL, object_key text NOT NULL, start_line integer NOT NULL DEFAULT 0,
    end_line integer NOT NULL DEFAULT 0, search_text text NOT NULL DEFAULT ''::text,
    attributes_json text NOT NULL DEFAULT '{}'::text, parent_type text NOT NULL DEFAULT ''::text,
    parent_name text NOT NULL DEFAULT ''::text, object_hash text NOT NULL DEFAULT ''::text,
    first_seen_at text NOT NULL DEFAULT ''::text, last_seen_at text NOT NULL DEFAULT ''::text,
    current_present integer NOT NULL DEFAULT 1, confidence real NOT NULL DEFAULT 0.0,
    CONSTRAINT config_search_objects_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS config_snapshots (
    id text NOT NULL, device_id text, hostname text, vendor text, "timestamp" text, trigger text, author text,
    tag text DEFAULT ''::text, file_path text, size integer DEFAULT 0, raw_hash text DEFAULT ''::text,
    normalized_hash text DEFAULT ''::text, line_count integer DEFAULT 0, section_count integer DEFAULT 0,
    integrity_status text DEFAULT 'unknown'::text, lifecycle_status text DEFAULT 'stored_raw'::text,
    normalizer_version text DEFAULT 'ncm-v1'::text, collected_at text DEFAULT ''::text, task_id text DEFAULT ''::text,
    policy_id text DEFAULT ''::text, config_type text DEFAULT 'running'::text, has_unsaved_changes integer DEFAULT 0,
    unsaved_diff_summary text DEFAULT ''::text, platform text DEFAULT ''::text, os_version text DEFAULT ''::text,
    collection_source text DEFAULT 'unknown'::text, collection_task_id text DEFAULT ''::text,
    change_ticket_id text DEFAULT ''::text, operator_id text DEFAULT ''::text, credential_id text DEFAULT ''::text,
    command_used text DEFAULT ''::text, validation_status text DEFAULT 'unknown'::text,
    validation_message text DEFAULT ''::text, is_duplicate integer DEFAULT 0, is_baseline integer DEFAULT 0,
    is_latest integer DEFAULT 0, parent_snapshot_id text DEFAULT ''::text, updated_at text DEFAULT ''::text,
    storage_backend text NOT NULL DEFAULT 'local'::text, storage_bucket text NOT NULL DEFAULT ''::text,
    object_key text NOT NULL DEFAULT ''::text, object_version_id text NOT NULL DEFAULT ''::text,
    object_size integer NOT NULL DEFAULT 0, object_sha256 text NOT NULL DEFAULT ''::text,
    content_type text NOT NULL DEFAULT ''::text, storage_status text NOT NULL DEFAULT 'LEGACY'::text,
    storage_error text NOT NULL DEFAULT ''::text, storage_updated_at text NOT NULL DEFAULT ''::text,
    storage_spool_path text NOT NULL DEFAULT ''::text, storage_config_id text,
    CONSTRAINT config_snapshots_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS config_template_compatibility (
    id text NOT NULL, template_id text NOT NULL, vendor text NOT NULL DEFAULT ''::text,
    platform text NOT NULL DEFAULT ''::text, model_pattern text NOT NULL DEFAULT ''::text,
    min_version text NOT NULL DEFAULT ''::text, max_version text NOT NULL DEFAULT ''::text,
    required_capabilities_json text NOT NULL DEFAULT '[]'::text,
    excluded_versions_json text NOT NULL DEFAULT '[]'::text,
    CONSTRAINT config_template_compatibility_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS config_template_favorites (
    template_id text NOT NULL, username text NOT NULL, created_at text NOT NULL,
    CONSTRAINT config_template_favorites_pkey PRIMARY KEY (template_id, username)
);
CREATE TABLE IF NOT EXISTS config_template_import_audit (
    id text NOT NULL, template_id text NOT NULL, source_type text NOT NULL DEFAULT 'custom'::text,
    source_name text NOT NULL DEFAULT ''::text, checksum text NOT NULL,
    expected_checksum text NOT NULL DEFAULT ''::text, signature_status text NOT NULL DEFAULT 'unsigned'::text,
    imported_by text NOT NULL, imported_at text NOT NULL, CONSTRAINT config_template_import_audit_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS config_template_parameter_profiles (
    id text NOT NULL, template_id text NOT NULL, template_version text NOT NULL, name text NOT NULL,
    description text NOT NULL DEFAULT ''::text, values_json text NOT NULL DEFAULT '{}'::text,
    value_sources_json text NOT NULL DEFAULT '{}'::text, scope text NOT NULL DEFAULT 'private'::text,
    is_default integer NOT NULL DEFAULT 0, created_by text NOT NULL DEFAULT ''::text, created_at text NOT NULL,
    updated_at text NOT NULL, CONSTRAINT config_template_parameter_profiles_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS config_template_render_history (
    id text NOT NULL, template_id text NOT NULL, template_version text NOT NULL,
    parameter_profile_id text NOT NULL DEFAULT ''::text, parameters_json text NOT NULL DEFAULT '{}'::text,
    rendered_output text NOT NULL DEFAULT ''::text, render_status text NOT NULL,
    validation_result_json text NOT NULL DEFAULT '{}'::text, created_by text NOT NULL DEFAULT ''::text,
    created_at text NOT NULL, CONSTRAINT config_template_render_history_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS config_template_reviews (
    id text NOT NULL, template_id text NOT NULL, template_version text NOT NULL, "action" text NOT NULL,
    note text NOT NULL DEFAULT ''::text, reviewer text NOT NULL, reviewed_at text NOT NULL,
    CONSTRAINT config_template_reviews_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS config_template_task_drafts (
    id text NOT NULL, template_id text NOT NULL, template_version text NOT NULL,
    parameter_profile_id text NOT NULL DEFAULT ''::text, parameters_json text NOT NULL DEFAULT '{}'::text,
    rendered_output text NOT NULL DEFAULT ''::text, render_summary_json text NOT NULL DEFAULT '{}'::text,
    risk_level text NOT NULL DEFAULT 'low'::text, validation_result_json text NOT NULL DEFAULT '{}'::text,
    "status" text NOT NULL DEFAULT 'draft'::text, created_by text NOT NULL DEFAULT ''::text, created_at text NOT NULL,
    updated_at text NOT NULL, CONSTRAINT config_template_task_drafts_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS config_template_tests (
    id text NOT NULL, template_id text NOT NULL, template_version text NOT NULL DEFAULT '1.0'::text, name text NOT NULL,
    parameters_json text NOT NULL DEFAULT '{}'::text, expected_contains_json text NOT NULL DEFAULT '[]'::text,
    expected_not_contains_json text NOT NULL DEFAULT '[]'::text, expected_risk_level text NOT NULL DEFAULT ''::text,
    enabled integer NOT NULL DEFAULT 1, last_status text NOT NULL DEFAULT 'never'::text,
    last_result_json text NOT NULL DEFAULT '{}'::text, last_run_at text NOT NULL DEFAULT ''::text,
    created_by text NOT NULL DEFAULT ''::text, created_at text NOT NULL, updated_at text NOT NULL,
    CONSTRAINT config_template_tests_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS config_template_versions (
    id text NOT NULL, template_id text NOT NULL, version text NOT NULL, "source" text NOT NULL,
    rollback_source text NOT NULL DEFAULT ''::text, variable_schema_json text NOT NULL DEFAULT '[]'::text,
    example_values_json text NOT NULL DEFAULT '{}'::text, render_options_json text NOT NULL DEFAULT '{}'::text,
    change_summary text NOT NULL DEFAULT ''::text, checksum text NOT NULL DEFAULT ''::text,
    "status" text NOT NULL DEFAULT 'draft'::text, created_by text NOT NULL DEFAULT ''::text, created_at text NOT NULL,
    published_at text NOT NULL DEFAULT ''::text, CONSTRAINT config_template_versions_pkey PRIMARY KEY (id),
    CONSTRAINT config_template_versions_template_id_version_key UNIQUE (template_id, version)
);
CREATE TABLE IF NOT EXISTS credential_password_sync_jobs (
    job_id text NOT NULL, credential_id text NOT NULL, new_password text DEFAULT ''::text,
    new_enable_password text DEFAULT ''::text, actor_username text DEFAULT ''::text,
    "status" text NOT NULL DEFAULT 'queued'::text, central_commit_status text NOT NULL DEFAULT 'pending'::text,
    created_at text NOT NULL, updated_at text NOT NULL, central_committed_at text DEFAULT ''::text,
    CONSTRAINT credential_password_sync_jobs_pkey PRIMARY KEY (job_id)
);
CREATE TABLE IF NOT EXISTS credential_password_sync_locks (
    credential_id text NOT NULL, job_id text NOT NULL, created_at text NOT NULL,
    CONSTRAINT credential_password_sync_locks_pkey PRIMARY KEY (credential_id),
    CONSTRAINT credential_password_sync_locks_job_id_key UNIQUE (job_id)
);
CREATE TABLE IF NOT EXISTS credential_password_sync_targets (
    job_target_id text NOT NULL, job_id text NOT NULL, device_id text NOT NULL, role text NOT NULL,
    target_username text DEFAULT ''::text, old_target_password text DEFAULT ''::text,
    old_admin_username text DEFAULT ''::text, old_admin_password text DEFAULT ''::text,
    old_enable_password text DEFAULT ''::text, device_snapshot_json text NOT NULL DEFAULT '{}'::text,
    CONSTRAINT credential_password_sync_targets_pkey PRIMARY KEY (job_target_id)
);
CREATE TABLE IF NOT EXISTS credentials (
    id text NOT NULL, credential_name text, credential_type text, username text DEFAULT ''::text,
    account_role text DEFAULT 'unbound'::text, encrypted_password text DEFAULT ''::text,
    enable_password text DEFAULT ''::text, private_key text DEFAULT ''::text, snmp_community text DEFAULT ''::text,
    created_at text, snmp_server text DEFAULT ''::text, snmp_security_level text NOT NULL DEFAULT 'authPriv'::text,
    snmp_auth_protocol text NOT NULL DEFAULT 'SHA'::text, snmp_auth_password text NOT NULL DEFAULT ''::text,
    snmp_priv_protocol text NOT NULL DEFAULT 'AES'::text, snmp_priv_password text NOT NULL DEFAULT ''::text,
    snmp_context_name text NOT NULL DEFAULT ''::text, CONSTRAINT credentials_pkey PRIMARY KEY (id),
    CONSTRAINT credentials_credential_name_key UNIQUE (credential_name)
);
CREATE TABLE IF NOT EXISTS custom_scenarios (
    id text NOT NULL, data_json text NOT NULL, tenant_id text, created_by text DEFAULT 'admin'::text, created_at text,
    updated_at text, CONSTRAINT custom_scenarios_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS device_collection_status (
    device_id text NOT NULL, collector text NOT NULL, "status" text NOT NULL DEFAULT 'unknown'::text,
    transport text DEFAULT ''::text, "source" text DEFAULT ''::text, last_attempt_at text, last_success_at text,
    duration_ms real, consecutive_failures integer DEFAULT 0, coverage_total integer DEFAULT 0,
    coverage_supported integer DEFAULT 0, error_code text DEFAULT ''::text, error_message text DEFAULT ''::text,
    metadata_json text DEFAULT '{}'::text, next_retry_at text, failure_class text DEFAULT ''::text,
    circuit_state text DEFAULT 'closed'::text, last_failure_at text, updated_at text NOT NULL,
    CONSTRAINT device_collection_status_pkey PRIMARY KEY (device_id, collector)
);
CREATE TABLE IF NOT EXISTS device_health_samples (
    ts text NOT NULL, device_id text NOT NULL, hostname text, "status" text, health_status text NOT NULL,
    health_score integer NOT NULL, open_alert_count integer DEFAULT 0, critical_open_alerts integer DEFAULT 0,
    major_open_alerts integer DEFAULT 0, warning_open_alerts integer DEFAULT 0, interface_down_count integer DEFAULT 0,
    interface_flap_count integer DEFAULT 0, high_util_interface_count integer DEFAULT 0,
    interface_error_count integer DEFAULT 0, health_summary text DEFAULT ''::text,
    health_reasons_json text DEFAULT '[]'::text, health_score_available integer NOT NULL DEFAULT 1,
    availability_status text NOT NULL DEFAULT 'unknown'::text, collection_status text NOT NULL DEFAULT 'unknown'::text,
    data_confidence integer NOT NULL DEFAULT 0, CONSTRAINT device_health_samples_pkey PRIMARY KEY (ts, device_id)
);
CREATE TABLE IF NOT EXISTS device_telemetry_hourly (
    ts_hour text NOT NULL, device_id text NOT NULL, samples integer DEFAULT 0, avg_cpu_load real, max_cpu_load real,
    avg_cpu_util real, max_cpu_util real, avg_mem_avail real, max_mem_avail real, avg_swap_util real,
    max_swap_util real, avg_io_wait real, max_io_wait real, avg_io_latency real, max_io_latency real,
    avg_disk_util real, max_disk_util real, avg_inode_util real, max_inode_util real, avg_tcp_conns real,
    max_tcp_conns real, avg_tcp_retrans real, max_tcp_retrans real, avg_tcp_estab real, max_tcp_estab real,
    avg_tcp_time_wait real, max_tcp_time_wait real, avg_tcp_close_wait real, max_tcp_close_wait real,
    avg_tcp_syn_recv real, max_tcp_syn_recv real, avg_tcp_listen real, max_tcp_listen real, avg_process_health real,
    CONSTRAINT device_telemetry_hourly_pkey PRIMARY KEY (ts_hour, device_id)
);
CREATE TABLE IF NOT EXISTS device_telemetry_samples (
    ts text NOT NULL, device_id text NOT NULL, cpu_load real, cpu_util real, mem_avail real, swap_util real,
    io_wait real, io_latency real, disk_util real, inode_util real, tcp_conns integer, tcp_retrans real,
    tcp_estab integer, tcp_time_wait integer, tcp_close_wait integer, tcp_syn_recv integer, tcp_listen integer,
    process_health integer, service_sshd integer DEFAULT 0, service_crond integer DEFAULT 0,
    service_docker integer DEFAULT 0, CONSTRAINT device_telemetry_samples_pkey PRIMARY KEY (ts, device_id)
);
CREATE TABLE IF NOT EXISTS device_types (
    id text NOT NULL, vendor text NOT NULL DEFAULT ''::text, model text NOT NULL DEFAULT ''::text,
    part_number text DEFAULT ''::text, u_height integer DEFAULT 1, device_role text DEFAULT 'switch'::text,
    is_full_depth integer DEFAULT 1, depth_class text NOT NULL DEFAULT 'unknown'::text, width_mm integer,
    depth_mm integer, height_mm integer, weight_kg numeric, dimension_status text NOT NULL DEFAULT 'unknown'::text,
    default_mount_kind text NOT NULL DEFAULT 'u_mount'::text, model_family text NOT NULL DEFAULT ''::text,
    catalog_key text NOT NULL DEFAULT ''::text, description text DEFAULT ''::text, created_at text, updated_at text,
    power_watts integer DEFAULT 0, CONSTRAINT device_types_pkey PRIMARY KEY (id),
    CONSTRAINT device_types_vendor_model_key UNIQUE (vendor, model)
);
CREATE TABLE IF NOT EXISTS devices (
    id text NOT NULL, hostname text, ip_address text, platform text, "status" text, compliance text, sn text,
    model text, version text, role text, site text, uptime text, connection_method text, username text, password text,
    current_config text, config_history text, cpu_usage integer DEFAULT 0, memory_usage integer DEFAULT 0,
    snmp_community text DEFAULT 'public'::text, snmp_port integer DEFAULT 161, snmp_cpu_oid text DEFAULT ''::text,
    snmp_memory_oid text DEFAULT ''::text, snmp_metric_profile_id text DEFAULT ''::text,
    cpu_history text DEFAULT '[]'::text, memory_history text DEFAULT '[]'::text, temp integer DEFAULT 35,
    fan_status text DEFAULT 'ok'::text, psu_status text DEFAULT 'redundant'::text, sys_name text, sys_location text,
    sys_contact text, credential_source text DEFAULT 'local'::text, vault_path text DEFAULT ''::text,
    ports_count integer DEFAULT 0, ports_bandwidth_gbps real DEFAULT 0.0, switching_capacity_gbps real DEFAULT 0.0,
    snmp_collection_enabled boolean NOT NULL DEFAULT true, normal_username text DEFAULT ''::text,
    normal_password text DEFAULT ''::text, admin_username text DEFAULT ''::text, admin_password text DEFAULT ''::text,
    auth_model text DEFAULT 'single'::text, normal_password_last_rotated text DEFAULT ''::text,
    normal_password_expires_at text DEFAULT ''::text, admin_password_last_rotated text DEFAULT ''::text,
    admin_password_expires_at text DEFAULT ''::text, enable_password_last_rotated text DEFAULT ''::text,
    enable_password_expires_at text DEFAULT ''::text, management_port integer DEFAULT 22, is_managed integer DEFAULT 0,
    takeover_error text DEFAULT ''::text, tenant_id text DEFAULT 'tenant-default'::text, site_id text DEFAULT ''::text,
    device_group_id text DEFAULT ''::text, rack_id text DEFAULT ''::text, device_type_id text DEFAULT ''::text,
    asset_tag text DEFAULT ''::text, serial_number text DEFAULT ''::text, os_version text DEFAULT ''::text,
    firmware_version text DEFAULT ''::text, lifecycle_status text DEFAULT 'staging'::text,
    purchase_date text DEFAULT ''::text, warranty_expire text DEFAULT ''::text, owner_team text DEFAULT ''::text,
    criticality text DEFAULT 'P3'::text, monitoring_enabled integer DEFAULT 1, config_backup_enabled integer DEFAULT 1,
    last_discovered text DEFAULT ''::text, collection_policy_json text DEFAULT '{}'::text,
    source_type text DEFAULT 'manual'::text, source_ref text DEFAULT ''::text, confidence real DEFAULT 1.0,
    last_confirmed_at text, last_observed_at text, confirmed_by text DEFAULT ''::text, asset_id text,
    credential_id text, admin_credential_id text DEFAULT ''::text, snmp_credential_id text DEFAULT ''::text,
    vendor text DEFAULT ''::text, enable_password text DEFAULT ''::text, priv_username text DEFAULT ''::text,
    onboarding_status text DEFAULT 'active'::text, onboarding_updated_at text DEFAULT ''::text,
    password_last_rotated text DEFAULT ''::text, password_expires_at text DEFAULT ''::text,
    rotation_status text DEFAULT ''::text, device_category text DEFAULT ''::text, function text DEFAULT ''::text,
    zone text DEFAULT 'Unknown'::text, power_watts integer DEFAULT 0,
    ssh_algorithm_profile text NOT NULL DEFAULT 'auto'::text, platform_profile_id text,
    platform_source text DEFAULT 'LEGACY'::text, platform_locked integer DEFAULT 0,
    ssh_host_key_fingerprint text DEFAULT ''::text, vsys_id text NOT NULL DEFAULT 'default'::text,
    ha_cluster_id text DEFAULT ''::text, ha_role text NOT NULL DEFAULT 'STANDALONE'::text,
    base_mac text DEFAULT ''::text,
    CONSTRAINT ck_devices_ssh_algorithm_profile CHECK ((ssh_algorithm_profile = ANY (ARRAY['auto'::text, 'modern'::text, 'legacy_compat'::text, 'legacy_break_glass'::text]))),
    CONSTRAINT devices_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS discovery_jobs (
    id text NOT NULL, job_type text NOT NULL, "target" text NOT NULL, "status" text NOT NULL, start_time text NOT NULL,
    finish_time text, result text DEFAULT '{}'::text, CONSTRAINT discovery_jobs_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS discovery_observations (
    id text NOT NULL, run_id text NOT NULL, source_device_id text, source_type text NOT NULL,
    observed_type text NOT NULL, observed_key text NOT NULL, payload_json text DEFAULT '{}'::text,
    confidence real DEFAULT 0.5, first_seen_at text NOT NULL, last_seen_at text NOT NULL, is_active integer DEFAULT 1,
    CONSTRAINT discovery_observations_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS discovery_runs (
    id text NOT NULL, run_type text NOT NULL DEFAULT 'network'::text, "status" text NOT NULL DEFAULT 'queued'::text,
    requested_by text DEFAULT 'system'::text, scope_json text DEFAULT '{}'::text, started_at text NOT NULL,
    completed_at text, summary_json text DEFAULT '{}'::text, CONSTRAINT discovery_runs_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS endpoint_history (
    id text NOT NULL, ip text NOT NULL, mac text NOT NULL, old_switch_id text, old_switch_port text, old_vlan text,
    new_switch_id text, new_switch_port text, new_vlan text, drift_type text NOT NULL, detected_at text NOT NULL,
    CONSTRAINT endpoint_history_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS events (
    event_id text NOT NULL, event_type text NOT NULL, event_source text NOT NULL, event_time text NOT NULL,
    payload text DEFAULT '{}'::text, CONSTRAINT events_pkey PRIMARY KEY (event_id)
);
CREATE TABLE IF NOT EXISTS execution_device_results (
    id text NOT NULL, execution_id text NOT NULL, device_id text, hostname text DEFAULT ''::text,
    ip_address text DEFAULT ''::text, "status" text DEFAULT 'pending'::text, error_message text DEFAULT ''::text,
    phases_json text DEFAULT '{}'::text, started_at text, completed_at text, duration_ms integer DEFAULT 0,
    phases_encrypted text, raw_output_expires_at text, CONSTRAINT execution_device_results_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS fiber_cables (
    id text NOT NULL, tenant_id text NOT NULL DEFAULT 'tenant-default'::text, site_id text NOT NULL,
    cable_code text NOT NULL, name text NOT NULL, fiber_mode text NOT NULL DEFAULT 'OS2'::text,
    core_count integer NOT NULL, length_m double precision, "status" text NOT NULL DEFAULT 'active'::text,
    a_location_id text, z_location_id text, metadata_json text NOT NULL DEFAULT '{}'::text,
    created_at text NOT NULL DEFAULT CURRENT_TIMESTAMP, updated_at text NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT fiber_cables_core_count_check CHECK ((core_count > 0)),
    CONSTRAINT fiber_cables_fiber_mode_check CHECK ((fiber_mode = ANY (ARRAY['OS2'::text, 'OM3'::text, 'OM4'::text, 'OM5'::text, 'OTHER'::text]))),
    CONSTRAINT fiber_cables_length_m_check CHECK (((length_m IS NULL) OR (length_m >= (0)::double precision))),
    CONSTRAINT fiber_cables_status_check CHECK ((status = ANY (ARRAY['active'::text, 'planned'::text, 'maintenance'::text, 'fault'::text, 'retired'::text]))),
    CONSTRAINT fiber_cables_pkey PRIMARY KEY (id),
    CONSTRAINT fiber_cables_site_id_cable_code_key UNIQUE (site_id, cable_code)
);
CREATE TABLE IF NOT EXISTS fiber_circuits (
    id text NOT NULL, tenant_id text NOT NULL DEFAULT 'tenant-default'::text, site_id text NOT NULL,
    circuit_code text NOT NULL, name text NOT NULL, role text NOT NULL DEFAULT 'standalone'::text,
    "status" text NOT NULL DEFAULT 'active'::text, endpoint_a_id text, endpoint_z_id text,
    core_ids_json text NOT NULL DEFAULT '[]'::text, cable_ids_json text NOT NULL DEFAULT '[]'::text,
    metadata_json text NOT NULL DEFAULT '{}'::text, created_at text NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at text NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT fiber_circuits_role_check CHECK ((role = ANY (ARRAY['primary'::text, 'backup'::text, 'standalone'::text]))),
    CONSTRAINT fiber_circuits_status_check CHECK ((status = ANY (ARRAY['active'::text, 'planned'::text, 'degraded'::text, 'down'::text, 'retired'::text]))),
    CONSTRAINT fiber_circuits_pkey PRIMARY KEY (id),
    CONSTRAINT fiber_circuits_site_id_circuit_code_key UNIQUE (site_id, circuit_code)
);
CREATE TABLE IF NOT EXISTS fiber_connections (
    id text NOT NULL, tenant_id text NOT NULL DEFAULT 'tenant-default'::text, site_id text NOT NULL,
    connection_type text NOT NULL, src_endpoint_id text NOT NULL, dst_endpoint_id text NOT NULL,
    is_exclusive integer NOT NULL DEFAULT 1, attenuation_db double precision,
    metadata_json text NOT NULL DEFAULT '{}'::text, created_at text NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT fiber_connections_check CHECK ((src_endpoint_id <> dst_endpoint_id)),
    CONSTRAINT fiber_connections_connection_type_check CHECK ((connection_type = ANY (ARRAY['patch'::text, 'splice'::text, 'pass_through'::text, 'breakout'::text]))),
    CONSTRAINT fiber_connections_is_exclusive_check CHECK ((is_exclusive = ANY (ARRAY[0, 1]))),
    CONSTRAINT fiber_connections_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS fiber_cores (
    id text NOT NULL, cable_id text NOT NULL, core_no integer NOT NULL, tube_color text NOT NULL DEFAULT ''::text,
    core_color text NOT NULL DEFAULT ''::text, "status" text NOT NULL DEFAULT 'free'::text,
    metadata_json text NOT NULL DEFAULT '{}'::text, created_at text NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at text NOT NULL DEFAULT CURRENT_TIMESTAMP, CONSTRAINT fiber_cores_core_no_check CHECK ((core_no > 0)),
    CONSTRAINT fiber_cores_status_check CHECK ((status = ANY (ARRAY['free'::text, 'in_use'::text, 'reserved'::text, 'fault'::text]))),
    CONSTRAINT fiber_cores_pkey PRIMARY KEY (id), CONSTRAINT fiber_cores_cable_id_core_no_key UNIQUE (cable_id, core_no)
);
CREATE TABLE IF NOT EXISTS fiber_enclosures (
    id text NOT NULL, tenant_id text NOT NULL DEFAULT 'tenant-default'::text, site_id text NOT NULL,
    enclosure_code text NOT NULL, name text NOT NULL, enclosure_type text NOT NULL DEFAULT 'splice_box'::text,
    location_id text, rack_id text, capacity_cores integer NOT NULL DEFAULT 24,
    "status" text NOT NULL DEFAULT 'active'::text, metadata_json text NOT NULL DEFAULT '{}'::text,
    created_at text NOT NULL DEFAULT CURRENT_TIMESTAMP, updated_at text NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT fiber_enclosures_capacity_cores_check CHECK ((capacity_cores >= 0)),
    CONSTRAINT fiber_enclosures_enclosure_type_check CHECK ((enclosure_type = ANY (ARRAY['splice_box'::text, 'terminal_box'::text, 'fdt'::text, 'fat'::text, 'joint_closure'::text, 'patch_panel'::text, 'other'::text]))),
    CONSTRAINT fiber_enclosures_status_check CHECK ((status = ANY (ARRAY['active'::text, 'planned'::text, 'maintenance'::text, 'retired'::text]))),
    CONSTRAINT fiber_enclosures_pkey PRIMARY KEY (id),
    CONSTRAINT fiber_enclosures_site_id_enclosure_code_key UNIQUE (site_id, enclosure_code)
);
CREATE TABLE IF NOT EXISTS fiber_endpoints (
    id text NOT NULL, tenant_id text NOT NULL DEFAULT 'tenant-default'::text, site_id text NOT NULL,
    endpoint_kind text NOT NULL, label text NOT NULL DEFAULT ''::text, device_id text, interface_id text,
    odf_frame_id text, odf_port_no integer, enclosure_id text, enclosure_port_no integer,
    port_face text NOT NULL DEFAULT 'none'::text, channel text NOT NULL DEFAULT 'single'::text, core_id text,
    end_side text NOT NULL DEFAULT 'none'::text, "status" text NOT NULL DEFAULT 'active'::text,
    metadata_json text NOT NULL DEFAULT '{}'::text, created_at text NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at text NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT fiber_endpoints_end_side_check CHECK ((end_side = ANY (ARRAY['A'::text, 'Z'::text, 'none'::text]))),
    CONSTRAINT fiber_endpoints_endpoint_kind_check CHECK ((endpoint_kind = ANY (ARRAY['interface_channel'::text, 'odf_port'::text, 'enclosure_port'::text, 'core_end'::text]))),
    CONSTRAINT fiber_endpoints_port_face_check CHECK ((port_face = ANY (ARRAY['front'::text, 'rear'::text, 'none'::text]))),
    CONSTRAINT fiber_endpoints_status_check CHECK ((status = ANY (ARRAY['active'::text, 'reserved'::text, 'fault'::text, 'retired'::text]))),
    CONSTRAINT fiber_endpoints_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS fiber_graph_meta (
    scope_key text NOT NULL, graph_revision integer NOT NULL DEFAULT 1,
    updated_at text NOT NULL DEFAULT CURRENT_TIMESTAMP, CONSTRAINT fiber_graph_meta_pkey PRIMARY KEY (scope_key)
);
CREATE TABLE IF NOT EXISTS fiber_measurements (
    id text NOT NULL, tenant_id text NOT NULL DEFAULT 'tenant-default'::text, site_id text, target_type text NOT NULL,
    target_id text NOT NULL, direction text NOT NULL DEFAULT 'A_to_Z'::text, wavelength_nm integer,
    loss_db double precision NOT NULL, unit text NOT NULL DEFAULT 'dB'::text,
    "source" text NOT NULL DEFAULT 'otdr'::text, measured_at text NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT fiber_measurements_direction_check CHECK ((direction = ANY (ARRAY['A_to_Z'::text, 'Z_to_A'::text, 'bidirectional'::text, 'forward'::text, 'reverse'::text]))),
    CONSTRAINT fiber_measurements_target_type_check CHECK ((target_type = ANY (ARRAY['core'::text, 'cable'::text, 'connection'::text, 'circuit'::text, 'endpoint'::text]))),
    CONSTRAINT fiber_measurements_wavelength_nm_check CHECK (((wavelength_nm IS NULL) OR (wavelength_nm > 0))),
    CONSTRAINT fiber_measurements_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS fiber_route_segments (
    id text NOT NULL, cable_id text NOT NULL, seq_no integer NOT NULL,
    segment_kind text NOT NULL DEFAULT 'conduit'::text, location_id text, plan_id text,
    shared_duct_code text NOT NULL DEFAULT ''::text, notes text NOT NULL DEFAULT ''::text,
    created_at text NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT fiber_route_segments_segment_kind_check CHECK ((segment_kind = ANY (ARRAY['conduit'::text, 'tray'::text, 'duct'::text, 'shaft'::text, 'manhole'::text, 'aerial'::text, 'riser'::text, 'direct_buried'::text, 'other'::text]))),
    CONSTRAINT fiber_route_segments_seq_no_check CHECK ((seq_no > 0)),
    CONSTRAINT fiber_route_segments_pkey PRIMARY KEY (id),
    CONSTRAINT fiber_route_segments_cable_id_seq_no_key UNIQUE (cable_id, seq_no)
);
CREATE TABLE IF NOT EXISTS global_notification_channels (
    platform text NOT NULL, webhook_url text, enabled integer DEFAULT 0, secret text DEFAULT ''::text,
    creator_username text, updated_at text, CONSTRAINT global_notification_channels_pkey PRIMARY KEY (platform)
);
CREATE TABLE IF NOT EXISTS global_vars (
    id text NOT NULL, "key" text, "value" text, created_at text DEFAULT ''::text, updated_at text DEFAULT ''::text,
    CONSTRAINT global_vars_pkey PRIMARY KEY (id), CONSTRAINT global_vars_key_key UNIQUE (key)
);
CREATE TABLE IF NOT EXISTS host_resource_samples (
    ts text NOT NULL, "status" text NOT NULL, cpu_percent real, memory_percent real, disk_percent real, load_1m real,
    process_memory_mb real, process_cpu_percent real, memory_used_gb real, memory_total_gb real, disk_used_gb real,
    disk_total_gb real, disk_free_gb real, uptime_hours real, database_ok integer DEFAULT 0,
    database_status text DEFAULT ''::text, CONSTRAINT host_resource_samples_pkey PRIMARY KEY (ts)
);
CREATE TABLE IF NOT EXISTS incident_ticket_events (
    id text NOT NULL, ticket_id text NOT NULL, event_type text NOT NULL, actor_id text NOT NULL DEFAULT ''::text,
    actor_username text NOT NULL DEFAULT ''::text, details_json jsonb NOT NULL DEFAULT '{}'::jsonb,
    source_status text NOT NULL DEFAULT ''::text, created_at timestamp with time zone NOT NULL DEFAULT now(),
    CONSTRAINT incident_ticket_events_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS incident_ticket_links (
    id text NOT NULL, ticket_id text NOT NULL, change_order_id text NOT NULL,
    linked_by_id text NOT NULL DEFAULT ''::text, linked_by_username text NOT NULL DEFAULT ''::text,
    created_at timestamp with time zone NOT NULL DEFAULT now(), CONSTRAINT incident_ticket_links_pkey PRIMARY KEY (id),
    CONSTRAINT incident_ticket_links_ticket_id_change_order_id_key UNIQUE (ticket_id, change_order_id)
);
CREATE TABLE IF NOT EXISTS incident_tickets (
    id text NOT NULL, ticket_number text NOT NULL, source_incident_id text NOT NULL, tenant_id text NOT NULL,
    title text NOT NULL, description text NOT NULL DEFAULT ''::text, severity text NOT NULL DEFAULT 'warning'::text,
    priority text NOT NULL DEFAULT 'P3'::text, "status" text NOT NULL DEFAULT 'open'::text, primary_device_id text,
    site_id text NOT NULL DEFAULT ''::text, device_group_id text NOT NULL DEFAULT ''::text, assigned_group_id text,
    assignee_id text, assignee_username text NOT NULL DEFAULT ''::text, created_by_id text NOT NULL DEFAULT ''::text,
    created_by_username text NOT NULL DEFAULT ''::text, merged_into_id text,
    source_status text NOT NULL DEFAULT ''::text, created_at timestamp with time zone NOT NULL DEFAULT now(),
    updated_at timestamp with time zone NOT NULL DEFAULT now(), closed_at timestamp with time zone,
    CONSTRAINT incident_tickets_status_check CHECK ((status = ANY (ARRAY['open'::text, 'in_progress'::text, 'pending_confirmation'::text, 'closed'::text, 'cancelled'::text, 'merged'::text]))),
    CONSTRAINT incident_tickets_pkey PRIMARY KEY (id),
    CONSTRAINT incident_tickets_source_incident_id_key UNIQUE (source_incident_id)
);
CREATE TABLE IF NOT EXISTS inspection_correlation_rules (
    id text NOT NULL, name text NOT NULL, name_zh text NOT NULL, description text DEFAULT ''::text,
    severity text NOT NULL DEFAULT 'warning'::text, suggestion text DEFAULT ''::text,
    conditions_json text NOT NULL DEFAULT '[]'::text, enabled integer DEFAULT 1, created_at text NOT NULL,
    updated_at text NOT NULL, CONSTRAINT inspection_correlation_rules_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS inspection_items (
    id text NOT NULL, name text NOT NULL, name_zh text NOT NULL, category text NOT NULL, check_key text NOT NULL,
    description text DEFAULT ''::text, method text DEFAULT 'SNMP'::text, command text DEFAULT ''::text,
    script_id text DEFAULT ''::text, warning_threshold real, critical_threshold real, vendor text DEFAULT ''::text,
    oid text DEFAULT ''::text, unit text NOT NULL DEFAULT ''::text,
    threshold_direction text NOT NULL DEFAULT 'above'::text, use_admin_creds integer DEFAULT 0,
    created_at text NOT NULL, updated_at text NOT NULL, parse_type text DEFAULT 'numeric'::text,
    textfsm_template text DEFAULT ''::text, parse_field text DEFAULT ''::text, parse_filter text DEFAULT ''::text,
    fallback_regex text DEFAULT ''::text, enabled integer DEFAULT 1, expected_value text DEFAULT ''::text,
    CONSTRAINT inspection_items_pkey PRIMARY KEY (id), CONSTRAINT inspection_items_check_key_key UNIQUE (check_key)
);
CREATE TABLE IF NOT EXISTS inspection_results (
    id text NOT NULL, run_id text NOT NULL, device_id text NOT NULL, hostname text DEFAULT ''::text,
    ip_address text DEFAULT ''::text, platform text DEFAULT ''::text, role text DEFAULT ''::text,
    site text DEFAULT ''::text, ping_ok integer DEFAULT 0, ping_latency_ms real, ssh_ok integer DEFAULT 0,
    ssh_error text DEFAULT ''::text, health_score integer, health_status text DEFAULT 'unknown'::text, cpu_usage real,
    memory_usage real, temperature real, fan_status text DEFAULT ''::text, psu_status text DEFAULT ''::text,
    interface_total integer DEFAULT 0, interface_up integer DEFAULT 0, interface_down integer DEFAULT 0,
    interface_flapping integer DEFAULT 0, interface_high_util integer DEFAULT 0, interface_errors integer DEFAULT 0,
    open_alerts integer DEFAULT 0, critical_alerts integer DEFAULT 0, compliance_status text DEFAULT 'unknown'::text,
    compliance_findings integer DEFAULT 0, findings_json text DEFAULT '[]'::text, metrics_json text DEFAULT '{}'::text,
    checked_at text NOT NULL, raw_outputs_json text DEFAULT '{}'::text, analysis_json text DEFAULT '[]'::text,
    correlated_risks_json text DEFAULT '[]'::text, exception_type text DEFAULT ''::text,
    CONSTRAINT inspection_results_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS inspection_runs (
    id text NOT NULL, schedule_id text, trigger_type text NOT NULL DEFAULT 'manual'::text,
    scope_type text NOT NULL DEFAULT 'all'::text, scope_filter text DEFAULT ''::text,
    "status" text NOT NULL DEFAULT 'pending'::text, started_at text NOT NULL, completed_at text,
    total_devices integer DEFAULT 0, success_count integer DEFAULT 0, failed_count integer DEFAULT 0,
    unreachable_count integer DEFAULT 0, healthy_count integer DEFAULT 0, warning_count integer DEFAULT 0,
    critical_count integer DEFAULT 0, avg_health_score real DEFAULT 0, summary_json text DEFAULT '{}'::text,
    created_by text DEFAULT 'system'::text, analysis_summary_json text DEFAULT '{}'::text,
    CONSTRAINT inspection_runs_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS inspection_schedules (
    id text NOT NULL, name text NOT NULL, cron_expr text NOT NULL, scope_type text NOT NULL DEFAULT 'all'::text,
    scope_filter text DEFAULT ''::text, enabled integer DEFAULT 1, created_by text DEFAULT 'system'::text,
    created_at text NOT NULL, updated_at text NOT NULL, last_run_at text, scheduled_at text DEFAULT ''::text,
    expires_at text DEFAULT ''::text, description text DEFAULT ''::text, check_items text DEFAULT '[]'::text,
    CONSTRAINT inspection_schedules_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS interface_telemetry_1m (
    ts_minute text NOT NULL, device_id text NOT NULL, interface_name text NOT NULL, samples integer DEFAULT 0,
    avg_in_bps real, max_in_bps real, avg_out_bps real, max_out_bps real, avg_bw_in_pct real, max_bw_in_pct real,
    avg_bw_out_pct real, max_bw_out_pct real, in_pkts_sum numeric DEFAULT 0, out_pkts_sum numeric DEFAULT 0,
    err_delta_sum numeric DEFAULT 0, discard_delta_sum numeric DEFAULT 0, fcs_sum numeric DEFAULT 0,
    CONSTRAINT interface_telemetry_1m_pkey PRIMARY KEY (ts_minute, device_id, interface_name)
);
CREATE TABLE IF NOT EXISTS interface_telemetry_raw (
    id SERIAL NOT NULL, ts text NOT NULL, device_id text NOT NULL, interface_name text NOT NULL, "status" text,
    speed_mbps real, in_bps real, out_bps real, bw_in_pct real, bw_out_pct real, in_pkts numeric(20,0),
    out_pkts numeric(20,0), in_errors bigint, out_errors bigint, in_discards bigint, out_discards bigint,
    fcs_errors numeric(20,0), frame_too_long_errors numeric(20,0), mac_rx_errors numeric(20,0),
    symbol_errors numeric(20,0), packet_counter_source text, fcs_source text,
    CONSTRAINT interface_telemetry_raw_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS interfaces (
    id text NOT NULL, device_id text NOT NULL, interface_name text NOT NULL, description text DEFAULT ''::text,
    admin_status text DEFAULT 'down'::text, oper_status text DEFAULT 'down'::text, mac_address text DEFAULT ''::text,
    mtu integer DEFAULT 1500, speed real DEFAULT 0.0, interface_type text DEFAULT 'physical'::text,
    duplex text DEFAULT 'auto'::text, bandwidth real DEFAULT 0.0, parent_interface_id text, channel_group integer,
    vrf_id text, switchport_mode text DEFAULT 'access'::text, access_vlan integer, native_vlan integer,
    allowed_vlans text DEFAULT ''::text, ip_enabled integer DEFAULT 0, last_flapped text,
    interface_role text NOT NULL DEFAULT 'unclassified'::text, utilization_warn_pct numeric(5,2) NOT NULL DEFAULT 60,
    utilization_high_pct numeric(5,2) NOT NULL DEFAULT 75, utilization_critical_pct numeric(5,2) NOT NULL DEFAULT 90,
    name_raw text DEFAULT ''::text, name_display text DEFAULT ''::text, primary_ip text DEFAULT ''::text,
    ip_address text DEFAULT ''::text, ip_prefix_length integer, ip_version integer, is_l3 boolean DEFAULT false,
    last_change text, last_seen text, lag_id text DEFAULT ''::text, vlan_mode text DEFAULT 'access'::text,
    source_type text DEFAULT 'manual'::text, source_ref text DEFAULT ''::text, confidence real DEFAULT 1.0,
    last_confirmed_at text, last_observed_at text, confirmed_by text DEFAULT ''::text,
    aggregation_protocol text NOT NULL DEFAULT ''::text, if_index integer, status_observed_at text,
    status_observation_source text NOT NULL DEFAULT ''::text, certified_admin_status text, certified_oper_status text,
    encap_vlan_id integer,
    CONSTRAINT interfaces_monitoring_role_chk CHECK ((interface_role = ANY (ARRAY['uplink'::text, 'wan'::text, 'transit'::text, 'server'::text, 'storage'::text, 'management'::text, 'access'::text, 'loopback'::text, 'other'::text, 'unclassified'::text]))),
    CONSTRAINT interfaces_monitoring_utilization_order_chk CHECK (((utilization_warn_pct >= (0)::numeric) AND (utilization_warn_pct < utilization_high_pct) AND (utilization_high_pct < utilization_critical_pct) AND (utilization_critical_pct <= (100)::numeric))),
    CONSTRAINT interfaces_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS ip_addresses (
    id text NOT NULL, subnet_id text NOT NULL, revision integer NOT NULL DEFAULT 1, address text NOT NULL, pool_id text,
    hostname text DEFAULT ''::text, device_id text, interface_name text DEFAULT ''::text,
    mac_address text DEFAULT ''::text, device_type text DEFAULT ''::text, "status" text DEFAULT 'active'::text,
    description text DEFAULT ''::text, last_seen text DEFAULT ''::text, created_at text NOT NULL,
    updated_at text NOT NULL, ip_address text DEFAULT ''::text, prefix_id text DEFAULT ''::text,
    vrf_id text DEFAULT ''::text, tenant_id text DEFAULT 'tenant-default'::text, site_id text DEFAULT ''::text,
    interface_id text, address_inet inet NOT NULL, ip_version integer DEFAULT 0, released_at text, available_after text,
    expires_at text, purpose text DEFAULT ''::text, requested_by text DEFAULT ''::text,
    source_type text DEFAULT 'manual'::text, source_ref text DEFAULT ''::text, last_confirmed_at text,
    confirmed_by text DEFAULT ''::text, address_space_id text, CONSTRAINT ip_addresses_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS ip_inventory (
    ip text NOT NULL, mask text NOT NULL DEFAULT '255.255.255.255'::text, device_id text NOT NULL DEFAULT ''::text,
    interface text NOT NULL DEFAULT ''::text, "type" text NOT NULL, last_seen text NOT NULL,
    vrf_name text NOT NULL DEFAULT 'default'::text,
    CONSTRAINT ip_inventory_pkey PRIMARY KEY (device_id, interface, vrf_name, ip)
);
CREATE TABLE IF NOT EXISTS ip_subnets (
    id text NOT NULL, name text NOT NULL DEFAULT ''::text, network text NOT NULL, prefix_len integer NOT NULL,
    vlan_id integer, vlan_name text DEFAULT ''::text, gateway text DEFAULT ''::text, description text DEFAULT ''::text,
    site text DEFAULT ''::text, "status" text DEFAULT 'active'::text, total_ips integer DEFAULT 0,
    used_ips integer DEFAULT 0, created_at text NOT NULL, updated_at text NOT NULL,
    CONSTRAINT ip_subnets_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS ipam_address_spaces (
    id text NOT NULL, security_tenant_id text NOT NULL, name text NOT NULL, kind text NOT NULL, vrf_id text,
    "status" text NOT NULL DEFAULT 'active'::text, revision integer NOT NULL DEFAULT 1, created_at text NOT NULL,
    updated_at text NOT NULL,
    CONSTRAINT ipam_address_spaces_kind_check CHECK ((kind = ANY (ARRAY['global'::text, 'vrf'::text]))),
    CONSTRAINT ipam_address_spaces_kind_vrf_chk CHECK ((((kind = 'global'::text) AND (vrf_id IS NULL)) OR ((kind = 'vrf'::text) AND (vrf_id IS NOT NULL)))),
    CONSTRAINT ipam_address_spaces_revision_check CHECK ((revision > 0)),
    CONSTRAINT ipam_address_spaces_status_check CHECK ((status = ANY (ARRAY['active'::text, 'inactive'::text]))),
    CONSTRAINT ipam_address_spaces_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS ipam_aggregates (
    id text NOT NULL, prefix text NOT NULL, prefix_cidr cidr NOT NULL, ip_version smallint NOT NULL,
    rir_id text NOT NULL, date_added text NOT NULL DEFAULT ''::text, description text NOT NULL DEFAULT ''::text,
    tenant_id text NOT NULL DEFAULT 'tenant-default'::text,
    created_at timestamp with time zone NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at timestamp with time zone NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT ipam_aggregates_ip_version_check CHECK ((ip_version = ANY (ARRAY[4, 6]))),
    CONSTRAINT ipam_aggregates_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS ipam_asns (
    id text NOT NULL, asn bigint NOT NULL, rir_id text NOT NULL, site_id text,
    description text NOT NULL DEFAULT ''::text, tenant_id text NOT NULL DEFAULT 'tenant-default'::text,
    created_at timestamp with time zone NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at timestamp with time zone NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT ipam_asns_asn_check CHECK (((asn >= 1) AND (asn <= '4294967295'::bigint))),
    CONSTRAINT ipam_asns_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS ipam_current_endpoint_observations (
    source_device_id text NOT NULL, observation_source text NOT NULL, context_source text NOT NULL,
    context_type text NOT NULL, local_context_key text NOT NULL DEFAULT ''::text,
    local_context_name text NOT NULL DEFAULT ''::text, ip_address inet NOT NULL, mac_address text NOT NULL,
    interface_name text NOT NULL DEFAULT ''::text, normalized_interface_name text NOT NULL DEFAULT ''::text,
    vlan_key smallint NOT NULL DEFAULT 0, generation bigint NOT NULL, observed_at timestamp with time zone NOT NULL,
    run_id text NOT NULL DEFAULT ''::text, metadata_json jsonb NOT NULL DEFAULT '{}'::jsonb,
    CONSTRAINT ck_ipam_current_endpoint_address_family CHECK ((((observation_source = 'arp'::text) AND (family(ip_address) = 4)) OR ((observation_source = 'ndp'::text) AND (family(ip_address) = 6)))),
    CONSTRAINT ck_ipam_current_endpoint_context_key CHECK (((context_type = 'unknown'::text) OR ((context_type = ANY (ARRAY['vrf'::text, 'global'::text])) AND (btrim(local_context_key) <> ''::text)))),
    CONSTRAINT ck_ipam_current_endpoint_observation_source CHECK ((observation_source = ANY (ARRAY['arp'::text, 'ndp'::text]))),
    CONSTRAINT ipam_current_endpoint_observations_context_source_check CHECK ((context_source = ANY (ARRAY['cli'::text, 'snmp'::text]))),
    CONSTRAINT ipam_current_endpoint_observations_context_type_check CHECK ((context_type = ANY (ARRAY['vrf'::text, 'global'::text, 'unknown'::text]))),
    CONSTRAINT ipam_current_endpoint_observations_generation_check CHECK ((generation > 0)),
    CONSTRAINT ipam_current_endpoint_observations_vlan_key_check CHECK (((vlan_key >= 0) AND (vlan_key <= 4094))),
    CONSTRAINT pk_ipam_current_endpoint_observations PRIMARY KEY (source_device_id, observation_source, context_source, context_type, local_context_key, ip_address, mac_address, normalized_interface_name, vlan_key)
);
CREATE TABLE IF NOT EXISTS ipam_current_fdb_observations (
    source_device_id text NOT NULL, observation_source text NOT NULL, context_source text NOT NULL,
    context_type text NOT NULL, local_context_key text NOT NULL DEFAULT ''::text,
    local_context_name text NOT NULL DEFAULT ''::text, mac_address text NOT NULL,
    interface_name text NOT NULL DEFAULT ''::text, normalized_interface_name text NOT NULL DEFAULT ''::text,
    vlan_key smallint NOT NULL DEFAULT 0, entry_type text NOT NULL DEFAULT ''::text, generation bigint NOT NULL,
    observed_at timestamp with time zone NOT NULL, run_id text NOT NULL DEFAULT ''::text,
    metadata_json jsonb NOT NULL DEFAULT '{}'::jsonb,
    CONSTRAINT ck_ipam_current_fdb_context_key CHECK (((context_type = 'unknown'::text) OR ((context_type = ANY (ARRAY['vrf'::text, 'global'::text])) AND (btrim(local_context_key) <> ''::text)))),
    CONSTRAINT ipam_current_fdb_observations_context_source_check CHECK ((context_source = ANY (ARRAY['cli'::text, 'snmp'::text]))),
    CONSTRAINT ipam_current_fdb_observations_context_type_check CHECK ((context_type = ANY (ARRAY['vrf'::text, 'global'::text, 'unknown'::text]))),
    CONSTRAINT ipam_current_fdb_observations_generation_check CHECK ((generation > 0)),
    CONSTRAINT ipam_current_fdb_observations_observation_source_check CHECK ((observation_source = 'fdb'::text)),
    CONSTRAINT ipam_current_fdb_observations_vlan_key_check CHECK (((vlan_key >= 0) AND (vlan_key <= 4094))),
    CONSTRAINT pk_ipam_current_fdb_observations PRIMARY KEY (source_device_id, observation_source, context_source, context_type, local_context_key, mac_address, normalized_interface_name, vlan_key)
);
CREATE TABLE IF NOT EXISTS ipam_current_fhrp_collection_states (
    device_id text NOT NULL, protocol text NOT NULL, latest_attempt_generation bigint NOT NULL DEFAULT 0,
    latest_status text NOT NULL DEFAULT 'never'::text,
    last_attempt_at timestamp with time zone NOT NULL DEFAULT CURRENT_TIMESTAMP,
    last_completed_at timestamp with time zone, last_success_generation bigint NOT NULL DEFAULT 0,
    last_success_at timestamp with time zone, current_row_count integer NOT NULL DEFAULT 0,
    last_error_code text NOT NULL DEFAULT ''::text, last_run_id text NOT NULL DEFAULT ''::text,
    updated_at timestamp with time zone NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT ck_ipam_current_fhrp_collection_state_count CHECK ((current_row_count >= 0)),
    CONSTRAINT ck_ipam_current_fhrp_collection_state_generation CHECK (((latest_attempt_generation >= 0) AND (last_success_generation >= 0))),
    CONSTRAINT ck_ipam_current_fhrp_collection_state_protocol CHECK ((protocol = ANY (ARRAY['hsrp'::text, 'vrrp'::text]))),
    CONSTRAINT ck_ipam_current_fhrp_collection_state_status CHECK ((latest_status = ANY (ARRAY['never'::text, 'running'::text, 'complete'::text, 'partial'::text, 'failed'::text, 'unsupported'::text]))),
    CONSTRAINT pk_ipam_current_fhrp_collection_states PRIMARY KEY (device_id, protocol)
);
CREATE TABLE IF NOT EXISTS ipam_current_fhrp_observations (
    device_id text NOT NULL, protocol text NOT NULL, group_id integer NOT NULL, address_family smallint NOT NULL,
    interface_name text NOT NULL, normalized_interface_name text NOT NULL, priority smallint, state text NOT NULL,
    master_address inet, virtual_ip inet, virtual_ip_key text NOT NULL DEFAULT ''::text, virtual_mac text,
    generation bigint NOT NULL, observed_at timestamp with time zone NOT NULL, run_id text NOT NULL DEFAULT ''::text,
    metadata_json jsonb NOT NULL DEFAULT '{}'::jsonb,
    CONSTRAINT ck_ipam_current_fhrp_observation_addresses CHECK ((((master_address IS NULL) OR ((address_family <> 0) AND (family(master_address) = address_family))) AND ((virtual_ip IS NULL) OR ((address_family <> 0) AND (family(virtual_ip) = address_family))))),
    CONSTRAINT ck_ipam_current_fhrp_observation_family CHECK ((address_family = ANY (ARRAY[0, 4, 6]))),
    CONSTRAINT ck_ipam_current_fhrp_observation_generation CHECK ((generation > 0)),
    CONSTRAINT ck_ipam_current_fhrp_observation_group CHECK ((group_id >= 0)),
    CONSTRAINT ck_ipam_current_fhrp_observation_priority CHECK (((priority IS NULL) OR ((priority >= 0) AND (priority <= 255)))),
    CONSTRAINT ck_ipam_current_fhrp_observation_protocol CHECK ((protocol = ANY (ARRAY['hsrp'::text, 'vrrp'::text]))),
    CONSTRAINT ck_ipam_current_fhrp_observation_state CHECK (((btrim(state) <> ''::text) AND (btrim(interface_name) <> ''::text) AND (btrim(normalized_interface_name) <> ''::text))),
    CONSTRAINT ck_ipam_current_fhrp_observation_virtual_ip_key CHECK ((((virtual_ip IS NULL) AND (virtual_ip_key = ''::text)) OR ((virtual_ip IS NOT NULL) AND (virtual_ip_key <> ''::text)))),
    CONSTRAINT ck_ipam_current_fhrp_observation_virtual_mac CHECK (((virtual_mac IS NULL) OR (virtual_mac ~ '^[0-9a-f]{2}(:[0-9a-f]{2}){5}$'::text))),
    CONSTRAINT pk_ipam_current_fhrp_observations PRIMARY KEY (device_id, protocol, address_family, group_id, normalized_interface_name, virtual_ip_key)
);
CREATE TABLE IF NOT EXISTS ipam_device_routing_contexts (
    id text NOT NULL, device_id text NOT NULL, context_source text NOT NULL, context_type text NOT NULL,
    local_context_key text NOT NULL, local_context_name text NOT NULL DEFAULT ''::text, address_space_id text NOT NULL,
    "status" text NOT NULL DEFAULT 'active'::text, revision integer NOT NULL DEFAULT 1,
    last_verified_at timestamp with time zone, created_at timestamp with time zone NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at timestamp with time zone NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT ipam_device_routing_contexts_context_source_check CHECK ((context_source = ANY (ARRAY['cli'::text, 'snmp'::text]))),
    CONSTRAINT ipam_device_routing_contexts_context_type_check CHECK ((context_type = ANY (ARRAY['vrf'::text, 'global'::text]))),
    CONSTRAINT ipam_device_routing_contexts_local_context_key_check CHECK ((btrim(local_context_key) <> ''::text)),
    CONSTRAINT ipam_device_routing_contexts_revision_check CHECK ((revision > 0)),
    CONSTRAINT ipam_device_routing_contexts_status_check CHECK ((status = ANY (ARRAY['active'::text, 'disabled'::text]))),
    CONSTRAINT ipam_device_routing_contexts_pkey PRIMARY KEY (id),
    CONSTRAINT uq_ipam_device_routing_context_identity UNIQUE (device_id, context_source, context_type, local_context_key)
);
CREATE TABLE IF NOT EXISTS ipam_dhcp_leases (
    id text NOT NULL, address text NOT NULL, revision integer NOT NULL DEFAULT 1, address_space_id text, pool_id text,
    external_id text, scope_status text NOT NULL DEFAULT 'scope_unknown'::text, mac_address text NOT NULL,
    hostname text DEFAULT ''::text, dhcp_server text DEFAULT ''::text, lease_state text DEFAULT 'active'::text,
    tenant_id text DEFAULT 'tenant-default'::text, lease_start text DEFAULT ''::text, lease_end text DEFAULT ''::text,
    created_at text NOT NULL, updated_at text NOT NULL,
    CONSTRAINT ck_ipam_lease_scope_link CHECK ((((pool_id IS NULL) AND (address_space_id IS NULL) AND (scope_status = 'scope_unknown'::text)) OR ((pool_id IS NOT NULL) AND (address_space_id IS NOT NULL) AND (scope_status = 'scope_resolved'::text)))),
    CONSTRAINT ck_ipam_lease_scope_status CHECK ((scope_status = ANY (ARRAY['scope_unknown'::text, 'scope_resolved'::text]))),
    CONSTRAINT ipam_dhcp_leases_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS ipam_discovery_observations (
    id text NOT NULL, snapshot_id text NOT NULL, source_type text NOT NULL, source_device_id text NOT NULL,
    source_device_name text NOT NULL DEFAULT ''::text, tenant_id text, site_id text, vrf_id text,
    vrf_context_status text NOT NULL DEFAULT 'unknown'::text, scope_status text NOT NULL DEFAULT 'scope_pending'::text,
    ip text, mac text, interface_name text NOT NULL DEFAULT ''::text, vlan text NOT NULL DEFAULT ''::text,
    source_identity_key text NOT NULL, source_observed_at text, timestamp_status text NOT NULL DEFAULT 'unknown'::text,
    projected_at text NOT NULL, CONSTRAINT ipam_discovery_observations_pkey PRIMARY KEY (id),
    CONSTRAINT ipam_discovery_observations_snapshot_id_source_identity_key_key UNIQUE (snapshot_id, source_identity_key)
);
CREATE TABLE IF NOT EXISTS ipam_discovery_scope_assertions (
    id text NOT NULL, observation_id text, source_identity_key text NOT NULL, subnet_id text NOT NULL,
    tenant_id text NOT NULL, site_id text NOT NULL, vrf_id text NOT NULL DEFAULT ''::text,
    subnet_prefix text NOT NULL DEFAULT ''::text, prior_scope_status text NOT NULL DEFAULT 'scope_pending'::text,
    prior_tenant_id text, prior_site_id text, prior_vrf_id text, asserted_by text NOT NULL DEFAULT ''::text,
    asserted_at text NOT NULL, confirmation text NOT NULL DEFAULT 'confirmed_scope'::text,
    CONSTRAINT ipam_discovery_scope_assertions_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS ipam_discovery_snapshots (
    id text NOT NULL, collector text NOT NULL, device_id text NOT NULL,
    source_device_name text NOT NULL DEFAULT ''::text, tenant_id text, site_id text, vrf_id text,
    vrf_context_status text NOT NULL DEFAULT 'unknown'::text, scope_status text NOT NULL DEFAULT 'scope_pending'::text,
    source_run_id text NOT NULL DEFAULT ''::text, source_version text NOT NULL,
    source_status text NOT NULL DEFAULT 'unknown'::text, coverage_status text NOT NULL DEFAULT 'unavailable'::text,
    coverage_complete smallint NOT NULL DEFAULT 0, coverage_reason text NOT NULL DEFAULT ''::text,
    entry_count integer NOT NULL DEFAULT 0, observed_at text, projected_at text NOT NULL,
    CONSTRAINT ipam_discovery_snapshots_pkey PRIMARY KEY (id),
    CONSTRAINT ipam_discovery_snapshots_collector_device_id_source_version_key UNIQUE (collector, device_id, source_version)
);
CREATE TABLE IF NOT EXISTS ipam_endpoint_collection_states (
    device_id text NOT NULL, observation_source text NOT NULL, context_source text NOT NULL, context_type text NOT NULL,
    local_context_key text NOT NULL DEFAULT ''::text, latest_attempt_generation bigint NOT NULL DEFAULT 0,
    latest_status text NOT NULL DEFAULT 'unsupported'::text,
    last_attempt_at timestamp with time zone NOT NULL DEFAULT CURRENT_TIMESTAMP,
    last_success_generation bigint NOT NULL DEFAULT 0, last_success_at timestamp with time zone,
    current_row_count integer NOT NULL DEFAULT 0, last_error_code text NOT NULL DEFAULT ''::text,
    last_run_id text NOT NULL DEFAULT ''::text, updated_at timestamp with time zone NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT ck_ipam_endpoint_state_context_key CHECK (((context_type = 'unknown'::text) OR ((context_type = ANY (ARRAY['vrf'::text, 'global'::text])) AND (btrim(local_context_key) <> ''::text)))),
    CONSTRAINT ck_ipam_endpoint_state_generation_order CHECK ((last_success_generation <= latest_attempt_generation)),
    CONSTRAINT ck_ipam_endpoint_state_source CHECK ((observation_source = ANY (ARRAY['arp'::text, 'fdb'::text, 'ndp'::text]))),
    CONSTRAINT ipam_endpoint_collection_states_context_source_check CHECK ((context_source = ANY (ARRAY['cli'::text, 'snmp'::text]))),
    CONSTRAINT ipam_endpoint_collection_states_context_type_check CHECK ((context_type = ANY (ARRAY['vrf'::text, 'global'::text, 'unknown'::text]))),
    CONSTRAINT ipam_endpoint_collection_states_current_row_count_check CHECK ((current_row_count >= 0)),
    CONSTRAINT ipam_endpoint_collection_states_last_success_generation_check CHECK ((last_success_generation >= 0)),
    CONSTRAINT ipam_endpoint_collection_states_latest_attempt_generation_check CHECK ((latest_attempt_generation >= 0)),
    CONSTRAINT ipam_endpoint_collection_states_latest_status_check CHECK ((latest_status = ANY (ARRAY['running'::text, 'complete'::text, 'partial'::text, 'failed'::text, 'unsupported'::text, 'scope_unknown'::text]))),
    CONSTRAINT pk_ipam_endpoint_collection_states PRIMARY KEY (device_id, observation_source, context_source, context_type, local_context_key)
);
CREATE TABLE IF NOT EXISTS ipam_fhrp_group_members (
    id text NOT NULL, group_id text NOT NULL, device_id text NOT NULL, interface_id text, interface_name text NOT NULL,
    normalized_interface_name text NOT NULL, role text, priority integer, "status" text NOT NULL DEFAULT 'active'::text,
    revision integer NOT NULL DEFAULT 1, created_at timestamp with time zone NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at timestamp with time zone NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT ipam_fhrp_group_members_interface_name_check CHECK ((btrim(interface_name) <> ''::text)),
    CONSTRAINT ipam_fhrp_group_members_normalized_interface_name_check CHECK ((btrim(normalized_interface_name) <> ''::text)),
    CONSTRAINT ipam_fhrp_group_members_priority_check CHECK (((priority >= 0) AND (priority <= 255))),
    CONSTRAINT ipam_fhrp_group_members_revision_check CHECK ((revision > 0)),
    CONSTRAINT ipam_fhrp_group_members_status_check CHECK ((status = ANY (ARRAY['active'::text, 'disabled'::text]))),
    CONSTRAINT ipam_fhrp_group_members_pkey PRIMARY KEY (id),
    CONSTRAINT uq_ipam_fhrp_group_member_interface UNIQUE (group_id, device_id, normalized_interface_name)
);
CREATE TABLE IF NOT EXISTS ipam_fhrp_group_vips (
    id text NOT NULL, group_id text NOT NULL, vip_id text NOT NULL,
    created_at timestamp with time zone NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT ipam_fhrp_group_vips_pkey PRIMARY KEY (id), CONSTRAINT uq_ipam_fhrp_group_vip_identity UNIQUE (vip_id)
);
CREATE TABLE IF NOT EXISTS ipam_fhrp_groups (
    id text NOT NULL, security_tenant_id text NOT NULL, address_space_id text NOT NULL, group_type text NOT NULL,
    protocol text NOT NULL, group_id text NOT NULL, address_family smallint NOT NULL,
    display_name text NOT NULL DEFAULT ''::text, "status" text NOT NULL DEFAULT 'active'::text,
    revision integer NOT NULL DEFAULT 1, created_at timestamp with time zone NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at timestamp with time zone NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT ck_ipam_fhrp_group_protocol CHECK ((((group_type = 'fhrp'::text) AND (protocol = ANY (ARRAY['hsrp'::text, 'vrrp'::text]))) OR ((group_type = 'anycast'::text) AND (protocol = 'anycast'::text)))),
    CONSTRAINT ipam_fhrp_groups_address_family_check CHECK ((address_family = ANY (ARRAY[4, 6]))),
    CONSTRAINT ipam_fhrp_groups_group_id_check CHECK ((btrim(group_id) <> ''::text)),
    CONSTRAINT ipam_fhrp_groups_group_type_check CHECK ((group_type = ANY (ARRAY['fhrp'::text, 'anycast'::text]))),
    CONSTRAINT ipam_fhrp_groups_protocol_check CHECK ((protocol = ANY (ARRAY['hsrp'::text, 'vrrp'::text, 'anycast'::text]))),
    CONSTRAINT ipam_fhrp_groups_revision_check CHECK ((revision > 0)),
    CONSTRAINT ipam_fhrp_groups_status_check CHECK ((status = ANY (ARRAY['active'::text, 'disabled'::text]))),
    CONSTRAINT ipam_fhrp_groups_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS ipam_idempotency_records (
    tenant_id text NOT NULL, operation text NOT NULL, idempotency_key text NOT NULL, request_hash text NOT NULL,
    response_json jsonb NOT NULL, resource_type text NOT NULL, resource_id text NOT NULL,
    created_at timestamp with time zone NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_ipam_idempotency_records_tenant_operation_key UNIQUE (tenant_id, operation, idempotency_key)
);
CREATE TABLE IF NOT EXISTS ipam_pools (
    id text NOT NULL, name text NOT NULL, prefix_id text NOT NULL, revision integer NOT NULL DEFAULT 1,
    address_space_id text, start_ip text NOT NULL, end_ip text NOT NULL, description text DEFAULT ''::text,
    "status" text DEFAULT 'active'::text, management_mode text, allocation_allowed boolean,
    mark_populated boolean NOT NULL DEFAULT false, mark_utilized boolean NOT NULL DEFAULT false,
    tenant_id text DEFAULT 'tenant-default'::text, created_at text NOT NULL, updated_at text NOT NULL,
    CONSTRAINT ck_ipam_pools_management_mode CHECK (((management_mode IS NULL) OR (management_mode = ANY (ARRAY['local_static'::text, 'reserved'::text, 'external_dhcp'::text, 'external_other'::text])))),
    CONSTRAINT ck_ipam_pools_mode_allocation CHECK (((management_mode IS NULL) OR (management_mode = 'local_static'::text) OR (allocation_allowed IS FALSE))),
    CONSTRAINT ipam_pools_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS ipam_rirs (
    id text NOT NULL, name text NOT NULL, slug text NOT NULL DEFAULT ''::text,
    is_private boolean NOT NULL DEFAULT false, description text NOT NULL DEFAULT ''::text,
    tenant_id text NOT NULL DEFAULT 'tenant-default'::text,
    created_at timestamp with time zone NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at timestamp with time zone NOT NULL DEFAULT CURRENT_TIMESTAMP, CONSTRAINT ipam_rirs_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS ipam_route_targets (
    id text NOT NULL, name text NOT NULL, description text NOT NULL DEFAULT ''::text,
    tenant_id text NOT NULL DEFAULT 'tenant-default'::text,
    created_at timestamp with time zone NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at timestamp with time zone NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT ipam_route_targets_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS ipam_vips (
    id text NOT NULL, address text NOT NULL, revision integer NOT NULL DEFAULT 1, address_inet inet, prefix_id text,
    address_space_id text, vip_type text NOT NULL, device_id text, interface_name text DEFAULT ''::text,
    description text DEFAULT ''::text, real_servers text DEFAULT ''::text, "status" text DEFAULT 'active'::text,
    tenant_id text DEFAULT 'tenant-default'::text, created_at text NOT NULL, updated_at text NOT NULL,
    backup_device_id text,
    CONSTRAINT ck_ipam_vips_scope_pair CHECK ((((prefix_id IS NULL) AND (address_space_id IS NULL) AND (address_inet IS NULL)) OR ((prefix_id IS NOT NULL) AND (address_space_id IS NOT NULL) AND (address_inet IS NOT NULL)))),
    CONSTRAINT ipam_vips_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS ipam_vlan_groups (
    id text NOT NULL, name text NOT NULL, slug text NOT NULL DEFAULT ''::text,
    scope_type text NOT NULL DEFAULT ''::text, scope_id text NOT NULL DEFAULT ''::text,
    min_vid integer NOT NULL DEFAULT 1, max_vid integer NOT NULL DEFAULT 4094,
    description text NOT NULL DEFAULT ''::text, tenant_id text NOT NULL DEFAULT 'tenant-default'::text,
    created_at timestamp with time zone NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at timestamp with time zone NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT ipam_vlan_groups_check CHECK ((((max_vid >= 1) AND (max_vid <= 4094)) AND (max_vid >= min_vid))),
    CONSTRAINT ipam_vlan_groups_min_vid_check CHECK (((min_vid >= 1) AND (min_vid <= 4094))),
    CONSTRAINT ipam_vlan_groups_scope_type_check CHECK ((scope_type = ANY (ARRAY[''::text, 'site'::text]))),
    CONSTRAINT ipam_vlan_groups_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS ipam_vrf_route_targets (
    vrf_id text NOT NULL, route_target_id text NOT NULL, direction text NOT NULL,
    created_at timestamp with time zone NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT ipam_vrf_route_targets_direction_check CHECK ((direction = ANY (ARRAY['import'::text, 'export'::text]))),
    CONSTRAINT ipam_vrf_route_targets_pkey PRIMARY KEY (vrf_id, route_target_id, direction)
);
CREATE TABLE IF NOT EXISTS job_artifacts (
    id text NOT NULL, job_id text NOT NULL, artifact_type text NOT NULL, name text NOT NULL, uri text NOT NULL,
    metadata_json text DEFAULT '{}'::text, created_at text NOT NULL, CONSTRAINT job_artifacts_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS job_events (
    id text NOT NULL, job_id text NOT NULL, event_type text NOT NULL, severity text DEFAULT 'info'::text,
    message text NOT NULL, details_json text DEFAULT '{}'::text, created_at text NOT NULL,
    CONSTRAINT job_events_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS job_steps (
    id text NOT NULL, job_id text NOT NULL, step_name text NOT NULL, step_order integer NOT NULL DEFAULT 0,
    "status" text NOT NULL DEFAULT 'queued'::text, started_at text, finished_at text,
    error_message text DEFAULT ''::text, result_json text DEFAULT '{}'::text, CONSTRAINT job_steps_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS job_targets (
    id text NOT NULL, job_id text NOT NULL, target_type text NOT NULL DEFAULT 'device'::text, target_id text NOT NULL,
    site_id text, vendor text, "status" text NOT NULL DEFAULT 'queued'::text, attempt_count integer DEFAULT 0,
    started_at text, finished_at text, error_message text DEFAULT ''::text, result_json text DEFAULT '{}'::text,
    CONSTRAINT job_targets_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS jobs (
    id text NOT NULL, device_id text, task_name text, "status" text, output text, created_at text,
    job_type text DEFAULT 'generic'::text, created_by text DEFAULT 'system'::text, started_at text, finished_at text,
    updated_at text, progress integer DEFAULT 0, total_targets integer DEFAULT 0, success_count integer DEFAULT 0,
    failed_count integer DEFAULT 0, cancel_requested integer DEFAULT 0, error_summary text DEFAULT ''::text,
    concurrency_limit integer DEFAULT 5, retry_limit integer DEFAULT 0, timeout_seconds integer DEFAULT 300,
    scope_json text DEFAULT '{}'::text, CONSTRAINT jobs_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS kb_product_alias (
    id text NOT NULL, tenant_id text NOT NULL, product_model_id text NOT NULL, alias text NOT NULL,
    normalized_alias text NOT NULL, alias_kind text NOT NULL DEFAULT 'exact'::text,
    "status" text NOT NULL DEFAULT 'draft'::text, created_by text NOT NULL, created_at text NOT NULL,
    updated_by text NOT NULL, updated_at text NOT NULL,
    CONSTRAINT kb_product_alias_alias_kind_check CHECK ((alias_kind = ANY (ARRAY['exact'::text, 'canonical'::text, 'prefix'::text, 'trigram'::text]))),
    CONSTRAINT kb_product_alias_status_check CHECK ((status = ANY (ARRAY['draft'::text, 'active'::text, 'disabled'::text, 'archived'::text, 'deleted'::text]))),
    CONSTRAINT kb_product_alias_pkey PRIMARY KEY (id),
    CONSTRAINT kb_product_alias_tenant_id_normalized_alias_alias_kind_key UNIQUE (tenant_id, normalized_alias, alias_kind)
);
CREATE TABLE IF NOT EXISTS kb_product_family (
    id text NOT NULL, tenant_id text NOT NULL, vendor_id text NOT NULL, code text NOT NULL, name text NOT NULL,
    "status" text NOT NULL DEFAULT 'active'::text, description text NOT NULL DEFAULT ''::text,
    metadata_json text NOT NULL DEFAULT '{}'::text, source_kind text NOT NULL DEFAULT 'custom'::text,
    created_by text NOT NULL, created_at text NOT NULL, updated_by text NOT NULL, updated_at text NOT NULL,
    CONSTRAINT kb_product_family_status_check CHECK ((status = ANY (ARRAY['draft'::text, 'active'::text, 'disabled'::text, 'archived'::text, 'deleted'::text]))),
    CONSTRAINT kb_product_family_pkey PRIMARY KEY (id),
    CONSTRAINT kb_product_family_tenant_id_id_key UNIQUE (tenant_id, id),
    CONSTRAINT kb_product_family_tenant_id_vendor_id_code_key UNIQUE (tenant_id, vendor_id, code)
);
CREATE TABLE IF NOT EXISTS kb_product_model (
    id text NOT NULL, tenant_id text NOT NULL, series_id text NOT NULL, code text NOT NULL, display_name text NOT NULL,
    "status" text NOT NULL DEFAULT 'draft'::text, description text NOT NULL DEFAULT ''::text,
    review_status text NOT NULL DEFAULT 'manual_review'::text, source_refs_json text NOT NULL DEFAULT '[]'::text,
    software_scope_json text NOT NULL DEFAULT '{}'::text,
    platform_binding_advisory_json text NOT NULL DEFAULT '{}'::text, metadata_json text NOT NULL DEFAULT '{}'::text,
    source_kind text NOT NULL DEFAULT 'custom'::text, created_by text NOT NULL, created_at text NOT NULL,
    updated_by text NOT NULL, updated_at text NOT NULL,
    CONSTRAINT kb_product_model_status_check CHECK ((status = ANY (ARRAY['draft'::text, 'active'::text, 'disabled'::text, 'archived'::text, 'deleted'::text]))),
    CONSTRAINT kb_product_model_pkey PRIMARY KEY (id),
    CONSTRAINT kb_product_model_tenant_id_id_key UNIQUE (tenant_id, id),
    CONSTRAINT kb_product_model_tenant_id_series_id_code_key UNIQUE (tenant_id, series_id, code)
);
CREATE TABLE IF NOT EXISTS kb_product_series (
    id text NOT NULL, tenant_id text NOT NULL, family_id text NOT NULL, code text NOT NULL, name text NOT NULL,
    "status" text NOT NULL DEFAULT 'active'::text, description text NOT NULL DEFAULT ''::text,
    metadata_json text NOT NULL DEFAULT '{}'::text, source_kind text NOT NULL DEFAULT 'custom'::text,
    created_by text NOT NULL, created_at text NOT NULL, updated_by text NOT NULL, updated_at text NOT NULL,
    CONSTRAINT kb_product_series_status_check CHECK ((status = ANY (ARRAY['draft'::text, 'active'::text, 'disabled'::text, 'archived'::text, 'deleted'::text]))),
    CONSTRAINT kb_product_series_pkey PRIMARY KEY (id),
    CONSTRAINT kb_product_series_tenant_id_family_id_code_key UNIQUE (tenant_id, family_id, code),
    CONSTRAINT kb_product_series_tenant_id_id_key UNIQUE (tenant_id, id)
);
CREATE TABLE IF NOT EXISTS kb_vendor (
    id text NOT NULL, tenant_id text NOT NULL, code text NOT NULL, name text NOT NULL,
    "status" text NOT NULL DEFAULT 'active'::text, description text NOT NULL DEFAULT ''::text,
    metadata_json text NOT NULL DEFAULT '{}'::text, source_kind text NOT NULL DEFAULT 'custom'::text,
    created_by text NOT NULL, created_at text NOT NULL, updated_by text NOT NULL, updated_at text NOT NULL,
    CONSTRAINT kb_vendor_status_check CHECK ((status = ANY (ARRAY['draft'::text, 'active'::text, 'disabled'::text, 'archived'::text, 'deleted'::text]))),
    CONSTRAINT kb_vendor_pkey PRIMARY KEY (id), CONSTRAINT kb_vendor_tenant_id_code_key UNIQUE (tenant_id, code),
    CONSTRAINT kb_vendor_tenant_id_id_key UNIQUE (tenant_id, id)
);
CREATE TABLE IF NOT EXISTS legacy_user_rbac_assignments (
    user_id text NOT NULL, previous_role text NOT NULL DEFAULT ''::text,
    previous_role_profile text NOT NULL DEFAULT ''::text, previous_scope_mode text NOT NULL DEFAULT ''::text,
    previous_scopes_json text NOT NULL DEFAULT '[]'::text, captured_at text NOT NULL,
    CONSTRAINT legacy_user_rbac_assignments_pkey PRIMARY KEY (user_id)
);
CREATE TABLE IF NOT EXISTS librenms_device_bindings (
    id text NOT NULL, tenant_id text NOT NULL, asset_id text NOT NULL, device_id text NOT NULL,
    instance_id text NOT NULL, librenms_device_id text, librenms_hostname text NOT NULL DEFAULT ''::text,
    collector_id text NOT NULL DEFAULT ''::text, poller_group text NOT NULL DEFAULT ''::text,
    desired_state text NOT NULL DEFAULT 'enabled'::text, sync_status text NOT NULL DEFAULT 'pending'::text,
    last_sync_at timestamp with time zone, last_discovery_at timestamp with time zone,
    last_poll_at timestamp with time zone, last_error_code text NOT NULL DEFAULT ''::text,
    last_error_text text NOT NULL DEFAULT ''::text,
    created_at timestamp with time zone NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at timestamp with time zone NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT librenms_device_bindings_asset_id_check CHECK ((btrim(asset_id) <> ''::text)),
    CONSTRAINT librenms_device_bindings_desired_state_check CHECK ((desired_state = ANY (ARRAY['enabled'::text, 'disabled'::text]))),
    CONSTRAINT librenms_device_bindings_librenms_device_id_check CHECK (((librenms_device_id IS NULL) OR (btrim(librenms_device_id) <> ''::text))),
    CONSTRAINT librenms_device_bindings_sync_status_check CHECK ((sync_status = ANY (ARRAY['pending'::text, 'synced'::text, 'failed'::text, 'disabled'::text]))),
    CONSTRAINT librenms_device_bindings_tenant_id_check CHECK ((btrim(tenant_id) <> ''::text)),
    CONSTRAINT librenms_device_bindings_pkey PRIMARY KEY (id), CONSTRAINT uq_librenms_bindings_device UNIQUE (device_id)
);
CREATE TABLE IF NOT EXISTS librenms_instances (
    id text NOT NULL, display_name text NOT NULL, base_url text NOT NULL, token_credential_id text,
    engine_version text NOT NULL DEFAULT ''::text, engine_commit text NOT NULL DEFAULT ''::text,
    enabled boolean NOT NULL DEFAULT false, health_state text NOT NULL DEFAULT 'unknown'::text,
    health_checked_at timestamp with time zone, health_error_code text NOT NULL DEFAULT ''::text,
    health_error_text text NOT NULL DEFAULT ''::text,
    created_at timestamp with time zone NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at timestamp with time zone NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT librenms_instances_base_url_check CHECK ((btrim(base_url) <> ''::text)),
    CONSTRAINT librenms_instances_display_name_check CHECK ((btrim(display_name) <> ''::text)),
    CONSTRAINT librenms_instances_health_state_check CHECK ((health_state = ANY (ARRAY['unknown'::text, 'healthy'::text, 'unavailable'::text, 'error'::text]))),
    CONSTRAINT librenms_instances_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS links (
    id text NOT NULL, link_key text, source_device_id text, source_hostname text, source_port text,
    source_port_normalized text, target_device_id text, target_hostname text, target_port text,
    target_port_normalized text, discovery_source text DEFAULT 'lldp'::text, confidence real DEFAULT 0.0,
    "status" text DEFAULT 'up'::text, is_inferred integer DEFAULT 0, evidence_count integer DEFAULT 1,
    metadata_json text DEFAULT '{}'::text, created_at text, updated_at text, last_seen text,
    CONSTRAINT links_pkey PRIMARY KEY (id), CONSTRAINT links_link_key_key UNIQUE (link_key)
);
CREATE TABLE IF NOT EXISTS locations (
    id text NOT NULL, tenant_id text NOT NULL DEFAULT 'tenant-default'::text, site_id text NOT NULL, parent_id text,
    location_type text NOT NULL, code text NOT NULL, name text NOT NULL, "status" text NOT NULL DEFAULT 'active'::text,
    revision integer NOT NULL DEFAULT 1, metadata_json text NOT NULL DEFAULT '{}'::text,
    created_at text NOT NULL DEFAULT CURRENT_TIMESTAMP, updated_at text NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT locations_location_type_check CHECK ((location_type = ANY (ARRAY['building'::text, 'floor'::text, 'server_room'::text, 'telecom_closet'::text, 'workshop'::text, 'zone'::text, 'column'::text, 'outdoor'::text, 'shaft'::text, 'manhole'::text]))),
    CONSTRAINT locations_status_check CHECK ((status = ANY (ARRAY['active'::text, 'planned'::text, 'decommissioned'::text]))),
    CONSTRAINT locations_pkey PRIMARY KEY (id), CONSTRAINT locations_site_id_code_key UNIQUE (site_id, code)
);
CREATE TABLE IF NOT EXISTS locator_dependency_generations (
    dependency_key text NOT NULL, scope text NOT NULL DEFAULT 'global'::text, generation bigint NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    CONSTRAINT locator_dependency_generations_generation_check CHECK ((generation > 0)),
    CONSTRAINT locator_dependency_generations_scope_check CHECK ((scope = 'global'::text)),
    CONSTRAINT locator_dependency_generations_pkey PRIMARY KEY (dependency_key)
);
CREATE TABLE IF NOT EXISTS locator_global_access_slots (
    purpose text NOT NULL DEFAULT 'ip_locator'::text, slot_id integer NOT NULL,
    lease_owner text NOT NULL DEFAULT ''::text, lease_token text NOT NULL DEFAULT ''::text,
    run_id text NOT NULL DEFAULT ''::text, lease_until timestamp with time zone,
    updated_at timestamp with time zone NOT NULL,
    CONSTRAINT locator_global_access_slots_slot_id_check CHECK ((slot_id >= 0)),
    CONSTRAINT locator_global_access_slots_pkey PRIMARY KEY (purpose, slot_id)
);
CREATE TABLE IF NOT EXISTS locator_history (
    id text NOT NULL, run_id text, tenant_id text NOT NULL DEFAULT 'tenant-default'::text,
    scope_hash text NOT NULL DEFAULT ''::text, network_domain_id text NOT NULL DEFAULT ''::text,
    site_id text NOT NULL DEFAULT ''::text, vrf_name text NOT NULL DEFAULT 'default'::text,
    target_ip text NOT NULL DEFAULT ''::text, outcome text NOT NULL DEFAULT ''::text,
    result_json jsonb NOT NULL DEFAULT '{}'::jsonb, "source" text NOT NULL DEFAULT 'ssh_cli'::text,
    generated_at timestamp with time zone NOT NULL, fresh_until timestamp with time zone NOT NULL,
    retain_until timestamp with time zone NOT NULL, created_at timestamp with time zone NOT NULL,
    CONSTRAINT locator_history_check CHECK ((retain_until >= generated_at)),
    CONSTRAINT locator_history_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS locator_invalidation_outbox (
    id text NOT NULL, event_key text NOT NULL, tenant_id text NOT NULL DEFAULT 'tenant-default'::text,
    scope_hash text NOT NULL DEFAULT ''::text, entity_type text NOT NULL, entity_id text NOT NULL,
    event_type text NOT NULL, generation bigint NOT NULL DEFAULT 0, payload_json jsonb NOT NULL DEFAULT '{}'::jsonb,
    "status" text NOT NULL DEFAULT 'pending'::text, attempts integer NOT NULL DEFAULT 0,
    available_at timestamp with time zone NOT NULL, lease_owner text NOT NULL DEFAULT ''::text,
    lease_token text NOT NULL DEFAULT ''::text, lease_until timestamp with time zone,
    last_error text NOT NULL DEFAULT ''::text, created_at timestamp with time zone NOT NULL,
    processed_at timestamp with time zone, updated_at timestamp with time zone NOT NULL,
    CONSTRAINT locator_invalidation_outbox_attempts_check CHECK ((attempts >= 0)),
    CONSTRAINT locator_invalidation_outbox_generation_check CHECK ((generation >= 0)),
    CONSTRAINT locator_invalidation_outbox_status_check CHECK ((status = ANY (ARRAY['pending'::text, 'processing'::text, 'processed'::text, 'failed'::text]))),
    CONSTRAINT locator_invalidation_outbox_pkey PRIMARY KEY (id),
    CONSTRAINT locator_invalidation_outbox_event_key_key UNIQUE (event_key)
);
CREATE TABLE IF NOT EXISTS locator_observations (
    id text NOT NULL, observation_key text NOT NULL, tenant_id text NOT NULL DEFAULT 'tenant-default'::text,
    scope_hash text NOT NULL DEFAULT ''::text, network_domain_id text NOT NULL DEFAULT ''::text,
    site_id text NOT NULL DEFAULT ''::text, vrf_name text NOT NULL DEFAULT 'default'::text, device_id text NOT NULL,
    observation_kind text NOT NULL, target_ip text NOT NULL DEFAULT ''::text, target_mac text NOT NULL DEFAULT ''::text,
    bridge_domain text NOT NULL DEFAULT ''::text, vlan_id integer, records_json jsonb NOT NULL DEFAULT '{}'::jsonb,
    coverage text NOT NULL DEFAULT 'targeted'::text, "source" text NOT NULL DEFAULT 'ssh_cli'::text,
    collected_at timestamp with time zone NOT NULL, fresh_until timestamp with time zone NOT NULL,
    retain_until timestamp with time zone NOT NULL, generation bigint NOT NULL DEFAULT 0,
    action_version text NOT NULL DEFAULT ''::text, parser_version text NOT NULL DEFAULT ''::text,
    schema_version text NOT NULL DEFAULT 'locator-v2'::text, query_task_id text,
    created_at timestamp with time zone NOT NULL, updated_at timestamp with time zone NOT NULL,
    CONSTRAINT locator_observations_check CHECK ((fresh_until >= collected_at)),
    CONSTRAINT locator_observations_check1 CHECK ((retain_until >= fresh_until)),
    CONSTRAINT locator_observations_coverage_check CHECK ((coverage = ANY (ARRAY['targeted'::text, 'full'::text, 'partial'::text, 'failed'::text]))),
    CONSTRAINT locator_observations_generation_check CHECK ((generation >= 0)),
    CONSTRAINT locator_observations_observation_kind_check CHECK ((observation_kind = ANY (ARRAY['route'::text, 'arp'::text, 'mac'::text, 'interface'::text, 'neighbor'::text, 'topology'::text, 'path'::text]))),
    CONSTRAINT locator_observations_pkey PRIMARY KEY (id),
    CONSTRAINT locator_observations_observation_key_key UNIQUE (observation_key)
);
CREATE TABLE IF NOT EXISTS locator_query_tasks (
    id text NOT NULL, query_key text NOT NULL, deployment_id text NOT NULL DEFAULT ''::text,
    tenant_id text NOT NULL DEFAULT 'tenant-default'::text, scope_hash text NOT NULL DEFAULT ''::text,
    network_domain_id text NOT NULL DEFAULT ''::text, site_id text NOT NULL DEFAULT ''::text,
    vrf_name text NOT NULL DEFAULT 'default'::text, start_device_id text NOT NULL DEFAULT ''::text,
    operation text NOT NULL, device_id text, target_ip text NOT NULL DEFAULT ''::text,
    target_mac text NOT NULL DEFAULT ''::text, bridge_domain text NOT NULL DEFAULT ''::text, vlan_id integer,
    target_json jsonb NOT NULL DEFAULT '{}'::jsonb, authorization_scope_hash text NOT NULL DEFAULT ''::text,
    action_version text NOT NULL DEFAULT ''::text, parser_version text NOT NULL DEFAULT ''::text,
    priority integer NOT NULL DEFAULT 100, "status" text NOT NULL DEFAULT 'pending'::text,
    available_at timestamp with time zone NOT NULL, deadline_at timestamp with time zone NOT NULL,
    lease_owner text NOT NULL DEFAULT ''::text, lease_token text NOT NULL DEFAULT ''::text,
    lease_until timestamp with time zone, attempt integer NOT NULL DEFAULT 0, max_attempts integer NOT NULL DEFAULT 2,
    generation bigint NOT NULL DEFAULT 0, payload_json jsonb NOT NULL DEFAULT '{}'::jsonb,
    result_json jsonb NOT NULL DEFAULT '{}'::jsonb, error_code text NOT NULL DEFAULT ''::text,
    error_message text NOT NULL DEFAULT ''::text, cancel_requested_at timestamp with time zone,
    created_at timestamp with time zone NOT NULL, started_at timestamp with time zone,
    completed_at timestamp with time zone, updated_at timestamp with time zone NOT NULL,
    CONSTRAINT locator_query_tasks_attempt_check CHECK ((attempt >= 0)),
    CONSTRAINT locator_query_tasks_generation_check CHECK ((generation >= 0)),
    CONSTRAINT locator_query_tasks_max_attempts_check CHECK ((max_attempts > 0)),
    CONSTRAINT locator_query_tasks_operation_check CHECK ((operation = ANY (ARRAY['route'::text, 'arp'::text, 'mac'::text, 'topology'::text, 'interface'::text, 'neighbor'::text]))),
    CONSTRAINT locator_query_tasks_priority_check CHECK ((priority >= 0)),
    CONSTRAINT locator_query_tasks_status_check CHECK ((status = ANY (ARRAY['pending'::text, 'running'::text, 'succeeded'::text, 'failed'::text, 'cancelled'::text, 'expired'::text]))),
    CONSTRAINT locator_query_tasks_pkey PRIMARY KEY (id),
    CONSTRAINT locator_query_tasks_query_key_key UNIQUE (query_key)
);
CREATE TABLE IF NOT EXISTS locator_run_tasks (
    run_id text NOT NULL, task_id text NOT NULL, relation_role text NOT NULL DEFAULT 'required'::text,
    required boolean NOT NULL DEFAULT true, "status" text NOT NULL DEFAULT 'subscribed'::text,
    created_at timestamp with time zone NOT NULL, updated_at timestamp with time zone NOT NULL,
    CONSTRAINT locator_run_tasks_status_check CHECK ((status = ANY (ARRAY['subscribed'::text, 'detached'::text, 'fulfilled'::text, 'failed'::text]))),
    CONSTRAINT locator_run_tasks_pkey PRIMARY KEY (run_id, task_id)
);
CREATE TABLE IF NOT EXISTS locator_runs (
    id text NOT NULL, owner_id text NOT NULL, deployment_id text NOT NULL DEFAULT ''::text,
    tenant_id text NOT NULL DEFAULT 'tenant-default'::text, scope_hash text NOT NULL DEFAULT ''::text,
    network_domain_id text NOT NULL DEFAULT ''::text, site_id text NOT NULL DEFAULT ''::text,
    vrf_name text NOT NULL DEFAULT 'default'::text, target_ip text NOT NULL,
    start_device_id text NOT NULL DEFAULT ''::text, "mode" text NOT NULL DEFAULT 'normal'::text,
    force_refresh boolean NOT NULL DEFAULT false, authorization_scope_hash text NOT NULL DEFAULT ''::text,
    "status" text NOT NULL DEFAULT 'queued'::text, deadline_at timestamp with time zone NOT NULL,
    result_json jsonb NOT NULL DEFAULT '{}'::jsonb, stats_json jsonb NOT NULL DEFAULT '{}'::jsonb,
    error_code text NOT NULL DEFAULT ''::text, error_message text NOT NULL DEFAULT ''::text,
    version bigint NOT NULL DEFAULT 1, cancel_requested_at timestamp with time zone,
    created_at timestamp with time zone NOT NULL, started_at timestamp with time zone,
    completed_at timestamp with time zone, updated_at timestamp with time zone NOT NULL,
    lease_owner text NOT NULL DEFAULT ''::text, lease_token text NOT NULL DEFAULT ''::text,
    lease_until timestamp with time zone, dependency_manifest_json jsonb NOT NULL DEFAULT '{}'::jsonb,
    CONSTRAINT locator_runs_mode_check CHECK ((mode = ANY (ARRAY['normal'::text, 'force_refresh'::text]))),
    CONSTRAINT locator_runs_status_check CHECK ((status = ANY (ARRAY['queued'::text, 'running'::text, 'completed'::text, 'partial'::text, 'failed'::text, 'cancelled'::text, 'needs_context'::text]))),
    CONSTRAINT locator_runs_target_ip_check CHECK ((btrim(target_ip) <> ''::text)),
    CONSTRAINT locator_runs_version_check CHECK ((version > 0)), CONSTRAINT locator_runs_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS login_failures (
    username text NOT NULL, count integer DEFAULT 0, locked_until real DEFAULT 0,
    CONSTRAINT login_failures_pkey PRIMARY KEY (username)
);
CREATE TABLE IF NOT EXISTS mac_change_log (
    id SERIAL NOT NULL, ip text NOT NULL, old_mac text NOT NULL, new_mac text NOT NULL,
    old_vendor text NOT NULL DEFAULT ''::text, new_vendor text NOT NULL DEFAULT ''::text,
    old_device text NOT NULL DEFAULT ''::text, new_device text NOT NULL DEFAULT ''::text, detected_at text NOT NULL,
    CONSTRAINT mac_change_log_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS mac_table (
    id text NOT NULL, device_id text NOT NULL, mac_address text NOT NULL, interface_name text NOT NULL,
    vlan_id integer NOT NULL, entry_type text NOT NULL DEFAULT 'dynamic'::text, last_updated text NOT NULL,
    CONSTRAINT mac_table_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS monitoring_collection_assignments (
    id text NOT NULL, asset_id text NOT NULL, collector_id text NOT NULL, module_variant_id text NOT NULL,
    credential_id text NOT NULL DEFAULT ''::text, auth_alias text NOT NULL DEFAULT ''::text,
    interval_seconds integer NOT NULL, scrape_timeout_seconds integer NOT NULL, enabled integer NOT NULL DEFAULT 1,
    source_type text NOT NULL DEFAULT 'PLAN'::text, source_plan_id text NOT NULL DEFAULT ''::text,
    assignment_hash text NOT NULL, last_compiled_at text, last_config_version integer, created_at text NOT NULL,
    updated_at text NOT NULL, CONSTRAINT monitoring_collection_assignments_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS monitoring_collection_plans (
    id text NOT NULL, name text NOT NULL, cli_platform text NOT NULL DEFAULT ''::text,
    description text NOT NULL DEFAULT ''::text, config_json text NOT NULL DEFAULT '{}'::text,
    enabled integer NOT NULL DEFAULT 1, created_at text NOT NULL, updated_at text NOT NULL,
    CONSTRAINT monitoring_collection_plans_pkey PRIMARY KEY (id),
    CONSTRAINT monitoring_collection_plans_name_key UNIQUE (name)
);
CREATE TABLE IF NOT EXISTS monitoring_collectors (
    id text NOT NULL, name text NOT NULL, code text NOT NULL, site_id text NOT NULL DEFAULT ''::text,
    collector_type text NOT NULL DEFAULT 'LOCAL'::text, "status" text NOT NULL DEFAULT 'UNKNOWN'::text,
    enabled integer NOT NULL DEFAULT 1, management_address text NOT NULL DEFAULT ''::text,
    remote_write_endpoint text NOT NULL DEFAULT ''::text, last_heartbeat_at text, last_config_version integer,
    last_config_applied_at text, last_config_status text NOT NULL DEFAULT ''::text,
    max_concurrency integer NOT NULL DEFAULT 8, queue_disk_limit_mb integer NOT NULL DEFAULT 2048,
    software_version text NOT NULL DEFAULT ''::text, vmagent_version text NOT NULL DEFAULT ''::text,
    snmp_exporter_version text NOT NULL DEFAULT ''::text, created_at text NOT NULL, updated_at text NOT NULL,
    CONSTRAINT monitoring_collectors_pkey PRIMARY KEY (id), CONSTRAINT monitoring_collectors_code_key UNIQUE (code)
);
CREATE TABLE IF NOT EXISTS monitoring_config_versions (
    id text NOT NULL, collector_id text NOT NULL, config_version integer NOT NULL,
    "status" text NOT NULL DEFAULT 'COMPILED'::text, artifact_path text NOT NULL DEFAULT ''::text,
    manifest_json text NOT NULL DEFAULT '{}'::text, checksum text NOT NULL DEFAULT ''::text,
    error_code text NOT NULL DEFAULT ''::text, error_message text NOT NULL DEFAULT ''::text, created_at text NOT NULL,
    applied_at text, rolled_back_at text, CONSTRAINT monitoring_config_versions_pkey PRIMARY KEY (id),
    CONSTRAINT monitoring_config_versions_collector_id_config_version_key UNIQUE (collector_id, config_version)
);
CREATE TABLE IF NOT EXISTS monitoring_incident_alerts (
    incident_id text NOT NULL, alert_id text NOT NULL, linked_at text NOT NULL, is_root integer NOT NULL DEFAULT 0,
    CONSTRAINT monitoring_incident_alerts_pkey PRIMARY KEY (incident_id, alert_id)
);
CREATE TABLE IF NOT EXISTS monitoring_incident_timeline (
    id text NOT NULL, incident_id text NOT NULL, event_type text NOT NULL, actor text NOT NULL DEFAULT ''::text,
    message text NOT NULL DEFAULT ''::text, details_json text NOT NULL DEFAULT '{}'::text, created_at text NOT NULL,
    CONSTRAINT monitoring_incident_timeline_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS monitoring_incidents (
    id text NOT NULL, incident_key text NOT NULL, title text NOT NULL, summary text NOT NULL DEFAULT ''::text,
    severity text NOT NULL DEFAULT 'warning'::text, "status" text NOT NULL DEFAULT 'open'::text,
    "source" text NOT NULL DEFAULT 'alert_events'::text, root_cause_alert_id text, primary_device_id text,
    site text DEFAULT ''::text, first_seen_at text NOT NULL, last_seen_at text NOT NULL,
    impact_device_count integer NOT NULL DEFAULT 0, impact_alert_count integer NOT NULL DEFAULT 0, acknowledged_by text,
    acknowledged_at text, assigned_to text, resolved_at text, created_at text NOT NULL, updated_at text NOT NULL,
    CONSTRAINT monitoring_incidents_pkey PRIMARY KEY (id),
    CONSTRAINT monitoring_incidents_incident_key_key UNIQUE (incident_key)
);
CREATE TABLE IF NOT EXISTS monitoring_metric_definitions (
    id text NOT NULL, metric_key text NOT NULL, semantic text NOT NULL DEFAULT ''::text,
    unit text NOT NULL DEFAULT ''::text, query text NOT NULL DEFAULT ''::text,
    metric_type text NOT NULL DEFAULT 'gauge'::text, enabled integer NOT NULL DEFAULT 1, created_at text NOT NULL,
    updated_at text NOT NULL, CONSTRAINT monitoring_metric_definitions_pkey PRIMARY KEY (id),
    CONSTRAINT monitoring_metric_definitions_metric_key_key UNIQUE (metric_key)
);
CREATE TABLE IF NOT EXISTS monitoring_shadow_comparisons (
    id text NOT NULL, asset_id text NOT NULL, metric_key text NOT NULL, native_value real, vm_value real, delta real,
    tolerance real NOT NULL DEFAULT 0.05, "status" text NOT NULL, sampled_at text NOT NULL,
    details_json text NOT NULL DEFAULT '{}'::text, CONSTRAINT monitoring_shadow_comparisons_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS monitoring_target_snapshots (
    id text NOT NULL, collector_id text NOT NULL, config_version integer NOT NULL,
    snapshot_json text NOT NULL DEFAULT '[]'::text, checksum text NOT NULL,
    is_last_known_good integer NOT NULL DEFAULT 0, created_at text NOT NULL,
    CONSTRAINT monitoring_target_snapshots_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS neighbor_table (
    id text NOT NULL, device_id text NOT NULL, local_interface text NOT NULL, neighbor_hostname text NOT NULL,
    neighbor_interface text NOT NULL, neighbor_ip text DEFAULT ''::text, protocol text NOT NULL,
    last_updated text NOT NULL, CONSTRAINT neighbor_table_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS network_device_access_slots (
    canonical_device_id text NOT NULL, purpose text NOT NULL DEFAULT 'ip_locator'::text,
    slot_id integer NOT NULL DEFAULT 0, lease_owner text NOT NULL DEFAULT ''::text,
    lease_token text NOT NULL DEFAULT ''::text, task_id text, lease_until timestamp with time zone,
    connection_state text NOT NULL DEFAULT 'idle'::text, last_acquired_at timestamp with time zone,
    updated_at timestamp with time zone NOT NULL,
    CONSTRAINT network_device_access_slots_connection_state_check CHECK ((connection_state = ANY (ARRAY['idle'::text, 'leased'::text, 'draining'::text]))),
    CONSTRAINT network_device_access_slots_slot_id_check CHECK ((slot_id >= 0)),
    CONSTRAINT network_device_access_slots_pkey PRIMARY KEY (canonical_device_id, purpose, slot_id)
);
CREATE TABLE IF NOT EXISTS network_endpoints (
    id text NOT NULL, ip text, mac text NOT NULL, hostname text NOT NULL DEFAULT ''::text,
    vendor text NOT NULL DEFAULT ''::text, os_type text NOT NULL DEFAULT ''::text,
    asset_type text NOT NULL DEFAULT 'host'::text, switch_id text NOT NULL, switch_port text NOT NULL,
    vlan text NOT NULL DEFAULT ''::text, vrf text NOT NULL DEFAULT ''::text, site text NOT NULL DEFAULT ''::text,
    source_type text NOT NULL DEFAULT 'arp'::text, confidence text NOT NULL DEFAULT '95%'::text,
    first_seen text NOT NULL, last_seen text NOT NULL, is_active integer NOT NULL DEFAULT 1,
    CONSTRAINT network_endpoints_pkey PRIMARY KEY (id), CONSTRAINT network_endpoints_ip_key UNIQUE (ip)
);
CREATE TABLE IF NOT EXISTS network_global_access_slots (
    purpose text NOT NULL DEFAULT 'network_ssh'::text, slot_id integer NOT NULL,
    lease_owner text NOT NULL DEFAULT ''::text, lease_token text NOT NULL DEFAULT ''::text,
    lease_until timestamp with time zone, updated_at timestamp with time zone NOT NULL,
    CONSTRAINT network_global_access_slots_slot_id_check CHECK ((slot_id >= 0)),
    CONSTRAINT network_global_access_slots_pkey PRIMARY KEY (purpose, slot_id)
);
CREATE TABLE IF NOT EXISTS notification_reads (
    user_id text NOT NULL, notification_id text NOT NULL, read_at text,
    CONSTRAINT notification_reads_pkey PRIMARY KEY (user_id, notification_id)
);
CREATE TABLE IF NOT EXISTS notification_smtp_configs (
    id text NOT NULL, tenant_id text NOT NULL DEFAULT 'tenant-default'::text,
    name text NOT NULL DEFAULT 'primary'::text, enabled boolean NOT NULL DEFAULT false,
    host text NOT NULL DEFAULT ''::text, port integer NOT NULL DEFAULT 587,
    security text NOT NULL DEFAULT 'starttls'::text, username text NOT NULL DEFAULT ''::text,
    password_ciphertext text NOT NULL DEFAULT ''::text, from_address text NOT NULL DEFAULT ''::text,
    from_name text NOT NULL DEFAULT 'Nexora'::text, reply_to text NOT NULL DEFAULT ''::text,
    connect_timeout_seconds integer NOT NULL DEFAULT 10, send_timeout_seconds integer NOT NULL DEFAULT 20,
    rate_limit_per_minute integer NOT NULL DEFAULT 60, created_by text NOT NULL DEFAULT 'system'::text,
    created_at timestamp with time zone NOT NULL DEFAULT clock_timestamp(),
    updated_by text NOT NULL DEFAULT 'system'::text,
    updated_at timestamp with time zone NOT NULL DEFAULT clock_timestamp(), display_name text NOT NULL DEFAULT ''::text,
    recipient_targets_json jsonb NOT NULL DEFAULT '[]'::jsonb,
    CONSTRAINT notification_smtp_configs_security_check CHECK ((security = ANY (ARRAY['ssl'::text, 'starttls'::text, 'none'::text]))),
    CONSTRAINT notification_smtp_configs_pkey PRIMARY KEY (id),
    CONSTRAINT notification_smtp_configs_tenant_id_name_key UNIQUE (tenant_id, name)
);
CREATE TABLE IF NOT EXISTS nsot_collection_templates (
    id text NOT NULL, name_zh text NOT NULL, name_en text NOT NULL, description_zh text NOT NULL DEFAULT ''::text,
    description_en text NOT NULL DEFAULT ''::text, collector_keys text NOT NULL DEFAULT '[]'::text,
    builtin integer NOT NULL DEFAULT 0, created_by text NOT NULL DEFAULT ''::text, created_at text NOT NULL,
    updated_at text NOT NULL, CONSTRAINT nsot_collection_templates_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS odf_frames (
    id character varying(50) NOT NULL, site_id character varying(50) NOT NULL,
    frame_code character varying(64) NOT NULL, name character varying(120) NOT NULL,
    vendor character varying(80) DEFAULT ''::character varying,
    model character varying(120) DEFAULT ''::character varying,
    floor character varying(100) DEFAULT ''::character varying,
    room character varying(100) DEFAULT ''::character varying,
    "row" character varying(50) DEFAULT ''::character varying,
    rack_id character varying(50) DEFAULT ''::character varying, tray_count integer NOT NULL DEFAULT 12,
    ports_per_tray integer NOT NULL DEFAULT 48, total_cores integer NOT NULL DEFAULT 576,
    connector_type character varying(24) NOT NULL DEFAULT 'LC/UPC'::character varying,
    fiber_mode character varying(24) NOT NULL DEFAULT 'OS2'::character varying,
    "status" character varying(24) NOT NULL DEFAULT 'active'::character varying, remarks text DEFAULT ''::text,
    created_at text DEFAULT ''::text, updated_at text DEFAULT ''::text, CONSTRAINT odf_frames_pkey PRIMARY KEY (id),
    CONSTRAINT odf_frames_frame_code_key UNIQUE (frame_code)
);
CREATE TABLE IF NOT EXISTS odf_ports (
    id character varying(50) NOT NULL, frame_id character varying(50) NOT NULL, tray_id character varying(50) NOT NULL,
    tray_no integer NOT NULL, port_no integer NOT NULL, port_code character varying(48) NOT NULL,
    "status" character varying(24) NOT NULL DEFAULT 'occupied'::character varying,
    allocation_state character varying(24) NOT NULL DEFAULT ''::character varying,
    fault_flag integer NOT NULL DEFAULT 0, fault_reason text DEFAULT ''::text,
    signal_status character varying(24) NOT NULL DEFAULT 'unmonitored'::character varying,
    fiber_type character varying(24) NOT NULL DEFAULT 'OS2'::character varying,
    connector_type character varying(24) NOT NULL DEFAULT 'LC/UPC'::character varying,
    a_device_id character varying(64) DEFAULT ''::character varying,
    a_device_name character varying(160) DEFAULT ''::character varying,
    a_interface_name character varying(120) DEFAULT ''::character varying,
    a_rack_name character varying(120) DEFAULT ''::character varying,
    z_endpoint_type character varying(24) NOT NULL DEFAULT 'device'::character varying,
    z_device_id character varying(64) DEFAULT ''::character varying,
    z_device_name character varying(160) DEFAULT ''::character varying,
    z_interface_name character varying(120) DEFAULT ''::character varying,
    z_odf_frame_id character varying(50) DEFAULT ''::character varying,
    z_odf_port_code character varying(48) DEFAULT ''::character varying,
    z_peer_label character varying(200) DEFAULT ''::character varying,
    cable_tag character varying(120) DEFAULT ''::character varying,
    circuit_id character varying(120) DEFAULT ''::character varying, attenuation_db real, remarks text DEFAULT ''::text,
    updated_by character varying(80) DEFAULT ''::character varying, updated_at text DEFAULT ''::text,
    CONSTRAINT odf_ports_pkey PRIMARY KEY (id), CONSTRAINT odf_ports_tray_id_port_no_key UNIQUE (tray_id, port_no)
);
CREATE TABLE IF NOT EXISTS odf_trays (
    id character varying(50) NOT NULL, frame_id character varying(50) NOT NULL, tray_no integer NOT NULL,
    tray_code character varying(32) NOT NULL, label character varying(160) DEFAULT ''::character varying,
    port_count integer NOT NULL DEFAULT 48, fiber_mode character varying(24) NOT NULL DEFAULT 'OS2'::character varying,
    connector_type character varying(24) NOT NULL DEFAULT 'LC/UPC'::character varying,
    "status" character varying(24) NOT NULL DEFAULT 'active'::character varying, remarks text DEFAULT ''::text,
    created_at text DEFAULT ''::text, updated_at text DEFAULT ''::text, CONSTRAINT odf_trays_pkey PRIMARY KEY (id),
    CONSTRAINT odf_trays_frame_id_tray_no_key UNIQUE (frame_id, tray_no)
);
CREATE TABLE IF NOT EXISTS official_source_suggestion (
    id text NOT NULL, tenant_id text NOT NULL, trace_id text NOT NULL, request_id text, query_hash text NOT NULL,
    vendor text NOT NULL, product_model text, software_release text, feature text, label text NOT NULL,
    suggested_url text NOT NULL, reviewed_url text, source_kind text NOT NULL,
    "status" text NOT NULL DEFAULT 'pending'::text, reviewer_id text, reviewed_at text, source_registry_id text,
    ingestion_job_id text, document_id text, recheck_trace_id text, recheck_status text, error_code text,
    created_at text NOT NULL, updated_at text NOT NULL, CONSTRAINT official_source_suggestion_pkey PRIMARY KEY (id),
    CONSTRAINT official_source_suggestion_tenant_id_trace_id_suggested_url_key UNIQUE (tenant_id, trace_id, suggested_url)
);
CREATE TABLE IF NOT EXISTS outbound_egress_ip_events (
    id text NOT NULL, node_id text NOT NULL, observed_at text NOT NULL, previous_ip text DEFAULT ''::text,
    confirmed_ip text DEFAULT ''::text, source_a_ip text DEFAULT ''::text, source_b_ip text DEFAULT ''::text,
    consistent boolean NOT NULL DEFAULT false, error_message text DEFAULT ''::text,
    public_ip_source character varying(32) DEFAULT 'unknown'::character varying,
    public_ip_verified boolean DEFAULT false, CONSTRAINT outbound_egress_ip_events_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS outbound_probe_nodes (
    id text NOT NULL, node_name text NOT NULL, node_type text NOT NULL DEFAULT 'platform-server'::text,
    source_ip text DEFAULT ''::text, enabled boolean NOT NULL DEFAULT true, last_seen_at text DEFAULT ''::text,
    created_at text NOT NULL, updated_at text NOT NULL, capabilities_json jsonb NOT NULL DEFAULT '{}'::jsonb,
    registry_version text NOT NULL DEFAULT '1'::text, CONSTRAINT outbound_probe_nodes_pkey PRIMARY KEY (id),
    CONSTRAINT outbound_probe_nodes_node_name_key UNIQUE (node_name)
);
CREATE TABLE IF NOT EXISTS outbound_probe_results (
    id text NOT NULL, run_id text NOT NULL, target_id text NOT NULL, target_name text NOT NULL,
    group_name text NOT NULL, probe_type text NOT NULL, sampled_at text NOT NULL,
    success boolean NOT NULL DEFAULT false, latency_ms real, error_type text, error_message text, resolved_ip text,
    http_status integer, dns_answers_json text NOT NULL DEFAULT '[]'::text, packet_loss_percent real,
    rtt_jitter_ms real, packets_sent bigint, packets_received bigint,
    packet_loss_source text NOT NULL DEFAULT 'unknown'::text, packet_loss_quality text NOT NULL DEFAULT 'unknown'::text,
    CONSTRAINT ck_outbound_probe_results_packet_counts CHECK ((((packets_sent IS NULL) AND (packets_received IS NULL)) OR ((packets_sent IS NOT NULL) AND (packets_received IS NOT NULL) AND (packets_sent > 0) AND (packets_received >= 0) AND (packets_received <= packets_sent)))),
    CONSTRAINT ck_outbound_probe_results_packet_loss_quality_m0362 CHECK ((packet_loss_quality = ANY (ARRAY['measured'::text, 'unweighted_legacy'::text, 'invalid'::text, 'unknown'::text]))),
    CONSTRAINT outbound_probe_results_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS outbound_probe_runs (
    id text NOT NULL, node_id text NOT NULL, started_at text NOT NULL, finished_at text NOT NULL,
    "status" text NOT NULL, raw_status text NOT NULL, status_reason text NOT NULL DEFAULT ''::text,
    success_count integer NOT NULL DEFAULT 0, total_targets integer NOT NULL DEFAULT 0,
    availability_percent real NOT NULL DEFAULT 0, average_latency_ms real, public_ip text DEFAULT ''::text,
    public_ip_changed boolean NOT NULL DEFAULT false, consecutive_failure_count integer NOT NULL DEFAULT 0,
    consecutive_recovery_count integer NOT NULL DEFAULT 0, group_status_json text NOT NULL DEFAULT '{}'::text,
    created_at text NOT NULL, public_ip_source character varying(32) DEFAULT 'unknown'::character varying,
    public_ip_verified boolean DEFAULT false, CONSTRAINT outbound_probe_runs_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS outbound_probe_samples (
    id text NOT NULL, "timestamp" text NOT NULL, success_count integer NOT NULL, total_targets integer NOT NULL,
    success_rate real NOT NULL, egress_ip text DEFAULT ''::text, avg_latency_ms real NOT NULL,
    node_id text DEFAULT ''::text, "status" text DEFAULT 'unknown'::text, status_reason text DEFAULT ''::text,
    public_ip_changed boolean NOT NULL DEFAULT false, consecutive_failure_count integer NOT NULL DEFAULT 0,
    consecutive_recovery_count integer NOT NULL DEFAULT 0, CONSTRAINT outbound_probe_samples_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS outbound_probe_targets (
    id text NOT NULL, target_name text NOT NULL, host text NOT NULL, port integer NOT NULL,
    probe_type text NOT NULL DEFAULT 'tcp'::text, is_active boolean NOT NULL DEFAULT true, created_at text NOT NULL,
    group_name text NOT NULL DEFAULT 'business'::text, url text DEFAULT ''::text,
    expected_status_code integer DEFAULT 200, expected_keyword text DEFAULT ''::text,
    timeout_ms integer NOT NULL DEFAULT 2000, enabled boolean NOT NULL DEFAULT true, updated_at text DEFAULT ''::text,
    tenant_id text NOT NULL DEFAULT 'tenant-default'::text, CONSTRAINT outbound_probe_targets_pkey PRIMARY KEY (id),
    CONSTRAINT outbound_probe_targets_target_name_key UNIQUE (target_name)
);
CREATE TABLE IF NOT EXISTS pam_access_requests (
    id text NOT NULL, asset_id text, device_id text DEFAULT ''::text, requester_user_id text DEFAULT ''::text,
    requester_username text DEFAULT ''::text, access_level text NOT NULL DEFAULT 'normal'::text,
    session_kind text DEFAULT 'ssh_terminal'::text, web_profile_id text DEFAULT ''::text, reason text DEFAULT ''::text,
    "status" text NOT NULL DEFAULT 'pending'::text, reviewer_username text DEFAULT ''::text,
    review_comment text DEFAULT ''::text, expires_at text DEFAULT ''::text, created_at text NOT NULL,
    updated_at text NOT NULL, session_id text DEFAULT ''::text, CONSTRAINT pam_access_requests_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS pam_approval_requests (
    id text NOT NULL, tenant_id text NOT NULL, session_id text, command_event_id text, requester_id text NOT NULL,
    approver_id text, state text NOT NULL DEFAULT 'pending'::text, reason text NOT NULL DEFAULT ''::text,
    mfa_verified integer NOT NULL DEFAULT 0, expires_at text, decided_at text, decision_note text,
    created_at text NOT NULL, CONSTRAINT pam_approval_requests_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS pam_batch_operations (
    id text NOT NULL, tenant_id text NOT NULL, created_by text NOT NULL,
    state text NOT NULL DEFAULT 'pending_approval'::text, target_ids_json text NOT NULL DEFAULT '[]'::text,
    max_targets integer NOT NULL DEFAULT 0, concurrency integer NOT NULL DEFAULT 1,
    canary_count integer NOT NULL DEFAULT 0, failure_threshold real NOT NULL DEFAULT 0.1,
    command_risk_level text NOT NULL DEFAULT 'L3'::text, blast_radius_json text NOT NULL DEFAULT '{}'::text,
    change_transaction_id text, scheduled_at text, completed_count integer NOT NULL DEFAULT 0,
    failed_count integer NOT NULL DEFAULT 0, stopped_reason text, created_at text NOT NULL, updated_at text NOT NULL,
    CONSTRAINT pam_batch_operations_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS pam_behavior_flags (
    id text NOT NULL, tenant_id text NOT NULL, user_id text, session_id text,
    risk_level text NOT NULL DEFAULT 'L1'::text, risk_score integer NOT NULL DEFAULT 0,
    signals_json text NOT NULL DEFAULT '{}'::text, state text NOT NULL DEFAULT 'open'::text, created_at text NOT NULL,
    reviewed_by text, reviewed_at text, CONSTRAINT pam_behavior_flags_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS pam_break_glass_events (
    id text NOT NULL, tenant_id text NOT NULL, grant_id text NOT NULL, subject_user_id text NOT NULL,
    reason text NOT NULL, mfa_verified integer NOT NULL DEFAULT 0,
    post_review_state text NOT NULL DEFAULT 'pending'::text, reviewed_by text, reviewed_at text,
    created_at text NOT NULL, CONSTRAINT pam_break_glass_events_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS pam_change_transactions (
    id text NOT NULL, tenant_id text NOT NULL, session_id text, device_id text, ticket_id text,
    state text NOT NULL DEFAULT 'draft'::text, risk_level text NOT NULL DEFAULT 'L3'::text, before_snapshot_id text,
    after_snapshot_id text, diff_json text NOT NULL DEFAULT '{}'::text,
    rollback_plan_json text NOT NULL DEFAULT '{}'::text, created_by text NOT NULL, approved_by text,
    created_at text NOT NULL, updated_at text NOT NULL, target_type text, target_name text, config_diff_id text,
    verification_state text DEFAULT 'pending'::text, rollback_state text DEFAULT 'not_requested'::text,
    commit_model text DEFAULT 'direct'::text, CONSTRAINT pam_change_transactions_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS pam_command_events (
    id text NOT NULL, operation_event_id text, session_id text NOT NULL, command_index integer NOT NULL,
    command_safe text NOT NULL, canonical_action text NOT NULL, vendor_platform text, cli_mode text,
    risk_level text NOT NULL DEFAULT 'L0'::text, risk_dimensions_json text NOT NULL DEFAULT '{}'::text,
    policy_decision text NOT NULL, confirmation_required integer NOT NULL DEFAULT 0,
    accepted_state text NOT NULL DEFAULT 'unknown'::text, execution_status text NOT NULL DEFAULT 'pending'::text,
    approval_id text, started_at text, finished_at text, created_at text NOT NULL,
    CONSTRAINT pam_command_events_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS pam_command_outputs (
    id text NOT NULL, command_event_id text NOT NULL, output_safe text NOT NULL DEFAULT ''::text,
    output_hash text NOT NULL, device_state text NOT NULL DEFAULT 'unknown'::text,
    dlp_categories_json text NOT NULL DEFAULT '[]'::text, recording_offset_start integer, recording_offset_end integer,
    created_at text NOT NULL, CONSTRAINT pam_command_outputs_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS pam_deferred_actions (
    id text NOT NULL, tenant_id text NOT NULL, session_id text, command_event_id text, action_code text NOT NULL,
    execute_at text NOT NULL, state text NOT NULL DEFAULT 'scheduled'::text,
    risk_level text NOT NULL DEFAULT 'L3'::text, reason text NOT NULL DEFAULT ''::text, created_by text NOT NULL,
    created_at text NOT NULL, updated_at text NOT NULL, CONSTRAINT pam_deferred_actions_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS pam_external_events (
    id text NOT NULL, tenant_id text NOT NULL, session_id text, event_type text NOT NULL,
    destination_type text NOT NULL, payload_json text NOT NULL DEFAULT '{}'::text,
    state text NOT NULL DEFAULT 'queued'::text, error_code text, created_at text NOT NULL, delivered_at text,
    CONSTRAINT pam_external_events_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS pam_file_transfer_events (
    id text NOT NULL, tenant_id text NOT NULL, session_id text, direction text NOT NULL, file_name_safe text NOT NULL,
    content_hash text NOT NULL, size_bytes integer NOT NULL DEFAULT 0,
    policy_decision text NOT NULL DEFAULT 'BLOCK'::text, actor_id text, created_at text NOT NULL,
    CONSTRAINT pam_file_transfer_events_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS pam_jit_grants (
    id text NOT NULL, tenant_id text NOT NULL, subject_user_id text NOT NULL,
    scope_json text NOT NULL DEFAULT '{}'::text, allowed_actions_json text NOT NULL DEFAULT '[]'::text,
    denied_actions_json text NOT NULL DEFAULT '[]'::text, starts_at text NOT NULL, ends_at text NOT NULL,
    reason text NOT NULL DEFAULT ''::text, created_by text NOT NULL, state text NOT NULL DEFAULT 'active'::text,
    break_glass integer NOT NULL DEFAULT 0, mfa_verified integer NOT NULL DEFAULT 0, created_at text NOT NULL,
    revoked_at text, CONSTRAINT pam_jit_grants_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS pam_operation_events (
    id text NOT NULL, tenant_id text NOT NULL, session_id text, source_type text NOT NULL, actor_id text,
    device_id text, action_code text NOT NULL, risk_level text NOT NULL DEFAULT 'L0'::text,
    policy_decision text NOT NULL, accepted_state text NOT NULL DEFAULT 'unknown'::text,
    metadata_json text NOT NULL DEFAULT '{}'::text, previous_hash text, event_hash text NOT NULL,
    created_at text NOT NULL, CONSTRAINT pam_operation_events_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS pam_policy_events (
    id text NOT NULL, session_id text, command_event_id text, event_type text NOT NULL, decision text NOT NULL,
    reason_code text NOT NULL, actor_id text, metadata_json text NOT NULL DEFAULT '{}'::text, created_at text NOT NULL,
    CONSTRAINT pam_policy_events_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS pam_privilege_events (
    id text NOT NULL, session_id text NOT NULL, from_mode text, to_mode text, actor_id text, evidence_safe text,
    created_at text NOT NULL, CONSTRAINT pam_privilege_events_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS pam_recordings (
    id text NOT NULL, session_id text NOT NULL, storage_uri text, sha256 text, size_bytes integer NOT NULL DEFAULT 0,
    retention_until text, "status" text NOT NULL DEFAULT 'active'::text, created_at text NOT NULL,
    CONSTRAINT pam_recordings_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS pam_rollback_checkpoints (
    id text NOT NULL, tenant_id text NOT NULL, change_transaction_id text NOT NULL, device_id text,
    checkpoint_type text NOT NULL DEFAULT 'pre_change'::text, snapshot_id text,
    health_state text NOT NULL DEFAULT 'unknown'::text, verification_state text NOT NULL DEFAULT 'pending'::text,
    rollback_state text NOT NULL DEFAULT 'not_requested'::text, details_json text NOT NULL DEFAULT '{}'::text,
    created_at text NOT NULL, updated_at text NOT NULL, CONSTRAINT pam_rollback_checkpoints_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS pam_session_interventions (
    id text NOT NULL, tenant_id text NOT NULL, session_id text NOT NULL, "action" text NOT NULL, actor_id text NOT NULL,
    reason text NOT NULL DEFAULT ''::text, created_at text NOT NULL,
    CONSTRAINT pam_session_interventions_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS pam_session_summaries (
    id text NOT NULL, tenant_id text NOT NULL, session_id text NOT NULL, summary_json text NOT NULL DEFAULT '{}'::text,
    generated_by text NOT NULL DEFAULT 'deterministic'::text, created_at text NOT NULL,
    CONSTRAINT pam_session_summaries_pkey PRIMARY KEY (id),
    CONSTRAINT pam_session_summaries_tenant_id_session_id_key UNIQUE (tenant_id, session_id)
);
CREATE TABLE IF NOT EXISTS pam_session_tokens (
    token text NOT NULL, request_id text NOT NULL, asset_id text NOT NULL,
    access_level text NOT NULL DEFAULT 'normal'::text, username text DEFAULT ''::text, expires_at text NOT NULL,
    consumed integer NOT NULL DEFAULT 0, created_at text NOT NULL,
    CONSTRAINT pam_session_tokens_pkey PRIMARY KEY (token)
);
CREATE TABLE IF NOT EXISTS pam_sessions (
    id text NOT NULL, request_id text DEFAULT ''::text, asset_id text DEFAULT ''::text, device_id text DEFAULT ''::text,
    requester_username text NOT NULL, access_level text NOT NULL DEFAULT 'normal'::text,
    session_kind text DEFAULT 'ssh_terminal'::text, login_username text DEFAULT ''::text,
    connect_method text DEFAULT 'web'::text, target_ip text DEFAULT ''::text, target_port integer DEFAULT 22,
    target_scheme text DEFAULT ''::text, target_path text DEFAULT '/'::text, web_profile_id text DEFAULT ''::text,
    agent_id text DEFAULT ''::text, agent_token_hash text DEFAULT ''::text, last_heartbeat_at text,
    recording_status text DEFAULT 'not_started'::text, "status" text NOT NULL DEFAULT 'connecting'::text,
    connected_at text, closed_at text, close_reason text DEFAULT ''::text, duration_seconds integer DEFAULT 0,
    command_count integer DEFAULT 0, recording_path text DEFAULT ''::text, risk_level text DEFAULT 'low'::text,
    risk_summary text DEFAULT ''::text, target_hostname text DEFAULT ''::text, archived integer DEFAULT 0,
    session_token text, token_expires_at text NOT NULL, token_consumed integer DEFAULT 0, created_at text NOT NULL,
    updated_at text NOT NULL, tenant_id text DEFAULT 'tenant-default'::text,
    source_type text DEFAULT 'interactive'::text, platform_user_id text, device_account_id text, recording_id text,
    last_event_hash text, recording_spool_path text NOT NULL DEFAULT ''::text,
    storage_backend text NOT NULL DEFAULT 'local'::text, storage_bucket text NOT NULL DEFAULT ''::text,
    object_key text NOT NULL DEFAULT ''::text, object_version_id text NOT NULL DEFAULT ''::text,
    object_size integer NOT NULL DEFAULT 0, object_sha256 text NOT NULL DEFAULT ''::text,
    content_type text NOT NULL DEFAULT ''::text, storage_status text NOT NULL DEFAULT 'LEGACY'::text,
    storage_error text NOT NULL DEFAULT ''::text, storage_updated_at text NOT NULL DEFAULT ''::text,
    storage_config_id text, remote_desktop_protocol text NOT NULL DEFAULT ''::text,
    remote_desktop_profile_id text NOT NULL DEFAULT ''::text, remote_desktop_ticket_hash text NOT NULL DEFAULT ''::text,
    remote_desktop_requester_id text NOT NULL DEFAULT ''::text,
    remote_desktop_lease_owner text NOT NULL DEFAULT ''::text, remote_desktop_lease_until timestamp with time zone,
    remote_desktop_guac_id text NOT NULL DEFAULT ''::text,
    remote_desktop_recording_closed boolean NOT NULL DEFAULT false, ssh_profile_id text NOT NULL DEFAULT ''::text,
    client_request_id text NOT NULL DEFAULT ''::text, client_request_fingerprint text NOT NULL DEFAULT ''::text,
    client_request_token text NOT NULL DEFAULT ''::text, CONSTRAINT pam_sessions_pkey PRIMARY KEY (id),
    CONSTRAINT pam_sessions_session_token_key UNIQUE (session_token)
);
CREATE TABLE IF NOT EXISTS pam_tacacs_reconciliations (
    id text NOT NULL, tenant_id text NOT NULL, session_id text, command_event_id text, nexora_action text NOT NULL,
    external_action text NOT NULL, matched integer NOT NULL DEFAULT 0, details_json text NOT NULL DEFAULT '{}'::text,
    created_at text NOT NULL, CONSTRAINT pam_tacacs_reconciliations_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS parser_template_audit_logs (
    id text NOT NULL, template_id text NOT NULL, version_id text, event_type text NOT NULL, actor_id text,
    actor_username text, metadata_json text NOT NULL DEFAULT '{}'::text, created_at text NOT NULL,
    CONSTRAINT parser_template_audit_logs_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS parser_template_versions (
    id text NOT NULL, template_id text NOT NULL, version_number integer NOT NULL,
    "status" text NOT NULL DEFAULT 'DRAFT'::text, content text NOT NULL, checksum text NOT NULL,
    field_contract_json text NOT NULL DEFAULT '{}'::text, test_summary_json text NOT NULL DEFAULT '{}'::text,
    created_by text DEFAULT ''::text, created_at text NOT NULL, updated_at text NOT NULL,
    submitted_by text DEFAULT ''::text, approved_by text DEFAULT ''::text, published_by text DEFAULT ''::text,
    lock_version integer NOT NULL DEFAULT 1, CONSTRAINT parser_template_versions_pkey PRIMARY KEY (id),
    CONSTRAINT parser_template_versions_template_id_version_number_key UNIQUE (template_id, version_number)
);
CREATE TABLE IF NOT EXISTS parser_templates (
    id text NOT NULL, tenant_id text, platform_profile_id text, platform_code text NOT NULL,
    template_code text NOT NULL, source_filename text NOT NULL DEFAULT ''::text, name text NOT NULL DEFAULT ''::text,
    "source" text NOT NULL DEFAULT 'CUSTOM'::text, "status" text NOT NULL DEFAULT 'ACTIVE'::text,
    created_by text DEFAULT ''::text, created_at text NOT NULL, updated_at text NOT NULL,
    lock_version integer NOT NULL DEFAULT 1, command text NOT NULL DEFAULT ''::text,
    CONSTRAINT parser_templates_template_code_check CHECK ((template_code ~ '^[A-Z][A-Z0-9_]{0,63}$'::text)),
    CONSTRAINT parser_templates_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS parser_test_samples (
    id text NOT NULL, template_version_id text NOT NULL, sample_name text NOT NULL, sample_output text NOT NULL,
    expected_records_json text NOT NULL DEFAULT '[]'::text, checksum text NOT NULL, created_by text DEFAULT ''::text,
    created_at text NOT NULL, sample_output_encrypted text, raw_output_expires_at text,
    CONSTRAINT parser_test_samples_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS password_reset_codes (
    id SERIAL NOT NULL, username text NOT NULL, code text NOT NULL, created_at real NOT NULL, expires_at real NOT NULL,
    used integer DEFAULT 0, CONSTRAINT password_reset_codes_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS password_rotation_notification_log (
    dedup_key text NOT NULL, device_id text NOT NULL, role text NOT NULL, event_type text NOT NULL,
    message text NOT NULL DEFAULT ''::text, notified_at timestamp with time zone NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT password_rotation_notification_log_event_type_check CHECK ((event_type = ANY (ARRAY['expiring'::text, 'expired'::text, 'failed'::text]))),
    CONSTRAINT password_rotation_notification_log_pkey PRIMARY KEY (dedup_key)
);
CREATE TABLE IF NOT EXISTS password_rotation_policy (
    id text NOT NULL, auto_rotate_enabled boolean NOT NULL DEFAULT false, interval_days integer NOT NULL DEFAULT 90,
    notify_days integer NOT NULL DEFAULT 14, schedule_hour integer NOT NULL DEFAULT 2,
    schedule_minute integer NOT NULL DEFAULT 0, included_roles_json text NOT NULL DEFAULT '["admin"]'::text,
    updated_by text NOT NULL DEFAULT ''::text, updated_at timestamp with time zone NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT password_rotation_policy_interval_days_check CHECK (((interval_days >= 1) AND (interval_days <= 3650))),
    CONSTRAINT password_rotation_policy_notify_days_check CHECK (((notify_days >= 1) AND (notify_days <= 365))),
    CONSTRAINT password_rotation_policy_schedule_hour_check CHECK (((schedule_hour >= 0) AND (schedule_hour <= 23))),
    CONSTRAINT password_rotation_policy_schedule_minute_check CHECK (((schedule_minute >= 0) AND (schedule_minute <= 59))),
    CONSTRAINT password_rotation_policy_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS path_measurements (
    id SERIAL NOT NULL, trace_id text NOT NULL, src_ip text NOT NULL, dst_ip text NOT NULL, hop_index integer NOT NULL,
    device_id integer, device_name text, interface_name text, vrf_name text DEFAULT 'default'::text, vlan_id integer,
    hop_ip text, icmp_rtt real, tcp_rtt real, loss real DEFAULT 0.0, cpu_usage real, memory_usage real,
    "status" text DEFAULT 'active'::text, "timestamp" text NOT NULL, CONSTRAINT path_measurements_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS performance_metrics (
    id text NOT NULL, device_id text, metric_name text NOT NULL, metric_value real NOT NULL, "timestamp" text NOT NULL,
    CONSTRAINT performance_metrics_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS physical_assets (
    id text NOT NULL, asset_type text NOT NULL DEFAULT 'server'::text, asset_tag text DEFAULT ''::text,
    serial_number text DEFAULT ''::text, vendor text DEFAULT ''::text, model text DEFAULT ''::text,
    hostname text DEFAULT ''::text, site_id text DEFAULT ''::text, rack text DEFAULT ''::text,
    rack_unit text DEFAULT ''::text, rack_id text, rack_position text, rack_mount_kind text,
    rack_location_status text NOT NULL DEFAULT 'unplaced'::text, management_ip text DEFAULT ''::text,
    business_ip text DEFAULT ''::text, device_role text DEFAULT ''::text, vlan text DEFAULT ''::text,
    uplink_switch text DEFAULT ''::text, uplink_port text DEFAULT ''::text, "status" text DEFAULT 'active'::text,
    purchase_date text DEFAULT ''::text, warranty_expiry text DEFAULT ''::text, department text DEFAULT ''::text,
    notes text DEFAULT ''::text, created_at text NOT NULL, updated_at text NOT NULL,
    lifecycle_status text DEFAULT 'staging'::text, platform text DEFAULT ''::text,
    connection_method text DEFAULT 'ssh'::text, username text DEFAULT ''::text, password text DEFAULT ''::text,
    normal_username text DEFAULT ''::text, normal_password text DEFAULT ''::text, admin_username text DEFAULT ''::text,
    admin_password text DEFAULT ''::text, enable_password text DEFAULT ''::text, auth_model text DEFAULT 'single'::text,
    normal_password_last_rotated text DEFAULT ''::text, normal_password_expires_at text DEFAULT ''::text,
    admin_password_last_rotated text DEFAULT ''::text, admin_password_expires_at text DEFAULT ''::text,
    enable_password_last_rotated text DEFAULT ''::text, enable_password_expires_at text DEFAULT ''::text,
    credential_id text DEFAULT ''::text, admin_credential_id text DEFAULT ''::text,
    snmp_credential_id text DEFAULT ''::text, credential_source text DEFAULT 'local'::text,
    vault_path text DEFAULT ''::text, requires_strict_audit integer DEFAULT 1,
    snmp_community text DEFAULT 'public'::text, snmp_port integer DEFAULT 161, management_port integer DEFAULT 22,
    is_managed integer DEFAULT 0, takeover_error text DEFAULT ''::text,
    credential_governance_mode text DEFAULT 'managed'::text, takeover_exempt_reason text DEFAULT ''::text,
    takeover_exempt_at text DEFAULT ''::text, asset_origin text DEFAULT 'new'::text,
    source_type text DEFAULT 'manual'::text, source_ref text DEFAULT ''::text, confidence real DEFAULT 1.0,
    last_confirmed_at text, last_observed_at text, confirmed_by text DEFAULT ''::text,
    u_height integer NOT NULL DEFAULT 1, planned_start_u integer, device_category text DEFAULT ''::text,
    function text DEFAULT ''::text, zone text DEFAULT 'Unknown'::text, power_watts integer DEFAULT 0,
    winrm_enabled boolean NOT NULL DEFAULT false, winrm_port integer NOT NULL DEFAULT 5986,
    winrm_auth_mode text NOT NULL DEFAULT 'ntlm'::text, winrm_tls_mode text NOT NULL DEFAULT 'pin_fingerprint'::text,
    winrm_cert_fingerprint text NOT NULL DEFAULT ''::text, ssh_algorithm_profile text NOT NULL DEFAULT 'auto'::text,
    ssh_host_key_fingerprint text DEFAULT ''::text, serial_number_source text NOT NULL DEFAULT ''::text,
    chassis_observed_at timestamp with time zone,
    CONSTRAINT ck_physical_assets_ssh_algorithm_profile CHECK ((ssh_algorithm_profile = ANY (ARRAY['auto'::text, 'modern'::text, 'legacy_compat'::text, 'legacy_break_glass'::text]))),
    CONSTRAINT ck_physical_assets_winrm_auth_mode CHECK ((winrm_auth_mode = ANY (ARRAY['ntlm'::text, 'basic'::text]))),
    CONSTRAINT ck_physical_assets_winrm_port CHECK (((winrm_port >= 1) AND (winrm_port <= 65535))),
    CONSTRAINT ck_physical_assets_winrm_tls_mode CHECK ((winrm_tls_mode = ANY (ARRAY['verify_ca'::text, 'pin_fingerprint'::text, 'insecure_lab'::text]))),
    CONSTRAINT physical_assets_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS platform_action_runs (
    id text NOT NULL, tenant_id text, device_id text NOT NULL, platform_profile_id text, platform_release_id text,
    action_code text NOT NULL, parser_template_version_id text, "status" text NOT NULL DEFAULT 'FAILED'::text,
    failure_stage text, error_code text, record_count integer NOT NULL DEFAULT 0,
    duration_ms integer NOT NULL DEFAULT 0, output_bytes integer NOT NULL DEFAULT 0,
    raw_output text NOT NULL DEFAULT '{}'::text, raw_output_encrypted text, raw_output_expires_at text,
    created_at text NOT NULL, CONSTRAINT platform_action_runs_duration_ms_check CHECK ((duration_ms >= 0)),
    CONSTRAINT platform_action_runs_output_bytes_check CHECK ((output_bytes >= 0)),
    CONSTRAINT platform_action_runs_record_count_check CHECK ((record_count >= 0)),
    CONSTRAINT platform_action_runs_status_check CHECK ((status = ANY (ARRAY['SUCCESS'::text, 'FAILED'::text]))),
    CONSTRAINT platform_action_runs_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS platform_identification_conflicts (
    id text NOT NULL, tenant_id text, device_id text NOT NULL, "status" text NOT NULL DEFAULT 'OPEN'::text,
    conflict_fingerprint text NOT NULL, platform_candidates_json jsonb NOT NULL DEFAULT '[]'::jsonb,
    observation_commands_json jsonb NOT NULL DEFAULT '[]'::jsonb, resolved_profile_id text, resolved_by text,
    resolution_reason text NOT NULL DEFAULT ''::text, created_at text NOT NULL, updated_at text NOT NULL,
    resolved_at text,
    CONSTRAINT platform_identification_conflicts_status_check CHECK ((status = ANY (ARRAY['OPEN'::text, 'RESOLVED'::text, 'IGNORED'::text]))),
    CONSTRAINT platform_identification_conflicts_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS platform_identification_rules (
    id text NOT NULL, platform_profile_id text NOT NULL, command text NOT NULL, match_type text NOT NULL,
    pattern text NOT NULL, logic_group text NOT NULL DEFAULT 'ALL'::text, rule_order integer NOT NULL DEFAULT 100,
    confidence real NOT NULL DEFAULT 0, negate integer NOT NULL DEFAULT 0, enabled integer NOT NULL DEFAULT 1,
    created_at text NOT NULL, CONSTRAINT platform_identification_rules_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS platform_profiles (
    id text NOT NULL, tenant_id text, platform_code text NOT NULL, name_zh text NOT NULL DEFAULT ''::text,
    name_en text NOT NULL DEFAULT ''::text, vendor text NOT NULL DEFAULT ''::text, connection_driver text NOT NULL,
    parser_platform text NOT NULL, "source" text NOT NULL DEFAULT 'CUSTOM'::text,
    "status" text NOT NULL DEFAULT 'ACTIVE'::text, description text DEFAULT ''::text, current_release_id text,
    created_by text DEFAULT ''::text, created_at text NOT NULL, updated_at text NOT NULL,
    lock_version integer NOT NULL DEFAULT 1, adaptation_status text NOT NULL DEFAULT 'UNVERIFIED'::text,
    sample_status text NOT NULL DEFAULT 'MISSING'::text,
    CONSTRAINT platform_profiles_platform_code_check CHECK ((platform_code ~ '^[a-z][a-z0-9_]{2,63}$'::text)),
    CONSTRAINT platform_profiles_source_check CHECK ((source = ANY (ARRAY['SYSTEM'::text, 'CUSTOM'::text, 'FORKED'::text]))),
    CONSTRAINT platform_profiles_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS platform_release_actions (
    id text NOT NULL, release_id text NOT NULL, action_code text NOT NULL, command text NOT NULL,
    parser_template_version_id text, field_contract_json text NOT NULL DEFAULT '{}'::text,
    command_checksum text NOT NULL DEFAULT ''::text, created_at text NOT NULL, updated_at text NOT NULL,
    CONSTRAINT platform_release_actions_pkey PRIMARY KEY (id),
    CONSTRAINT platform_release_actions_release_id_action_code_key UNIQUE (release_id, action_code)
);
CREATE TABLE IF NOT EXISTS platform_release_audit_logs (
    id text NOT NULL, release_id text NOT NULL, event_type text NOT NULL, actor_id text, actor_username text,
    metadata_json text NOT NULL DEFAULT '{}'::text, created_at text NOT NULL,
    CONSTRAINT platform_release_audit_logs_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS platform_releases (
    id text NOT NULL, profile_id text NOT NULL, release_number integer NOT NULL,
    "status" text NOT NULL DEFAULT 'DRAFT'::text, connection_driver text NOT NULL, parser_platform text NOT NULL,
    safety_policy_json text NOT NULL DEFAULT '{}'::text, checksum text NOT NULL DEFAULT ''::text,
    validation_status text NOT NULL DEFAULT 'PENDING'::text, validation_result_json text NOT NULL DEFAULT '{}'::text,
    created_by text DEFAULT ''::text, submitted_by text DEFAULT ''::text, approved_by text DEFAULT ''::text,
    published_by text DEFAULT ''::text, created_at text NOT NULL, updated_at text NOT NULL,
    lock_version integer NOT NULL DEFAULT 1,
    CONSTRAINT ck_platform_releases_status CHECK ((status = ANY (ARRAY['DRAFT'::text, 'IN_REVIEW'::text, 'APPROVED'::text, 'PUBLISHED'::text, 'DEPRECATED'::text]))) NOT VALID,
    CONSTRAINT platform_releases_pkey PRIMARY KEY (id),
    CONSTRAINT platform_releases_profile_id_release_number_key UNIQUE (profile_id, release_number)
);
CREATE TABLE IF NOT EXISTS playbook_execution_approvals (
    id text NOT NULL, execution_id text NOT NULL, tenant_id text, step_path text NOT NULL,
    title text NOT NULL DEFAULT ''::text, message text NOT NULL DEFAULT ''::text,
    required_role text NOT NULL DEFAULT 'Administrator'::text, "status" text NOT NULL DEFAULT 'PENDING'::text,
    requested_by text NOT NULL DEFAULT ''::text, requested_by_username text NOT NULL DEFAULT ''::text,
    requested_by_role text NOT NULL DEFAULT ''::text, decided_by text, decided_by_username text,
    decision_reason text NOT NULL DEFAULT ''::text, created_at text NOT NULL, decided_at text, updated_at text NOT NULL,
    CONSTRAINT playbook_execution_approvals_required_role_check CHECK ((required_role = 'Administrator'::text)),
    CONSTRAINT playbook_execution_approvals_status_check CHECK ((status = ANY (ARRAY['PENDING'::text, 'APPROVED'::text, 'REJECTED'::text]))),
    CONSTRAINT playbook_execution_approvals_pkey PRIMARY KEY (id),
    CONSTRAINT playbook_execution_approvals_execution_id_step_path_key UNIQUE (execution_id, step_path)
);
CREATE TABLE IF NOT EXISTS playbook_executions (
    id text NOT NULL, scenario_id text, scenario_name text, platform text DEFAULT 'cisco_ios'::text,
    device_ids text DEFAULT '[]'::text, variables text DEFAULT '{}'::text, "status" text DEFAULT 'pending'::text,
    dry_run integer DEFAULT 0, author text DEFAULT 'admin'::text, concurrency integer DEFAULT 1,
    phases_json text DEFAULT '{}'::text, results_json text DEFAULT '{}'::text, total_devices integer DEFAULT 0,
    success_count integer DEFAULT 0, failed_count integer DEFAULT 0, partial_count integer DEFAULT 0, created_at text,
    updated_at text, playbook_version_id text, tenant_id text, results_encrypted text, raw_output_expires_at text,
    commit_confirmed_ttl integer NOT NULL DEFAULT 0, CONSTRAINT playbook_executions_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS playbook_release_audit_logs (
    id text NOT NULL, playbook_id text NOT NULL, playbook_version_id text, event_type text NOT NULL, actor_id text,
    actor_username text, platform_release_ids_json text NOT NULL DEFAULT '[]'::text,
    metadata_json text NOT NULL DEFAULT '{}'::text, created_at text NOT NULL,
    CONSTRAINT playbook_release_audit_logs_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS playbook_versions (
    id text NOT NULL, playbook_id text NOT NULL, tenant_id text, version_number integer NOT NULL,
    "status" text NOT NULL DEFAULT 'DRAFT'::text, name text NOT NULL DEFAULT ''::text,
    definition_json text NOT NULL DEFAULT '{}'::text, checksum text NOT NULL,
    validation_status text NOT NULL DEFAULT 'PENDING'::text, validation_result_json text NOT NULL DEFAULT '{}'::text,
    created_by text DEFAULT ''::text, submitted_by text, approved_by text, published_by text, created_at text NOT NULL,
    updated_at text NOT NULL, published_at text, lock_version integer NOT NULL DEFAULT 1,
    CONSTRAINT playbook_versions_status_check CHECK ((status = ANY (ARRAY['DRAFT'::text, 'IN_REVIEW'::text, 'APPROVED'::text, 'PUBLISHED'::text, 'DEPRECATED'::text, 'SNAPSHOT'::text]))),
    CONSTRAINT playbook_versions_pkey PRIMARY KEY (id),
    CONSTRAINT playbook_versions_playbook_id_version_number_key UNIQUE (playbook_id, version_number)
);
CREATE TABLE IF NOT EXISTS prefix_classification_history (
    id text NOT NULL, prefix_id text NOT NULL, collection_run_id text DEFAULT ''::text,
    previous_type text DEFAULT ''::text, next_type text DEFAULT ''::text, confidence real DEFAULT 0,
    "source" text DEFAULT ''::text, evidence_json text DEFAULT '{}'::text, created_at text NOT NULL,
    CONSTRAINT prefix_classification_history_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS prefix_observations (
    id text NOT NULL, prefix_id text NOT NULL, collection_run_id text NOT NULL, source_device_id text DEFAULT ''::text,
    source_type text NOT NULL, observed_value text NOT NULL, evidence_json text DEFAULT '{}'::text,
    confidence real DEFAULT 0, first_seen_at text NOT NULL, last_seen_at text NOT NULL, miss_count integer DEFAULT 0,
    is_active integer DEFAULT 1, CONSTRAINT prefix_observations_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS prefixes (
    id text NOT NULL, prefix text NOT NULL, revision integer NOT NULL DEFAULT 1, vrf_id text, vlan_id text,
    site_id text, tenant_id text, "status" text DEFAULT 'active'::text, name text DEFAULT ''::text,
    gateway text DEFAULT ''::text, description text DEFAULT ''::text, created_at text DEFAULT ''::text,
    updated_at text DEFAULT ''::text, parent_prefix_id text, network_type text DEFAULT 'server'::text,
    gateway_device_id text, gateway_interface_id text, traceable integer DEFAULT 1, prefix_cidr cidr NOT NULL,
    ip_version integer DEFAULT 0, prefix_len integer DEFAULT 0, classification_status text DEFAULT 'auto'::text,
    classification_source text DEFAULT 'auto'::text, classification_confidence real DEFAULT 0,
    classification_rule_version text DEFAULT 'prefix-classification-v1'::text, manual_override integer DEFAULT 0,
    manual_network_type text DEFAULT ''::text, mixed_network integer DEFAULT 0,
    address_roles_json text DEFAULT '[]'::text, discovered_devices_json text DEFAULT '[]'::text,
    observed_interfaces_json text DEFAULT '[]'::text, observed_vlans_json text DEFAULT '[]'::text,
    observed_vrfs_json text DEFAULT '[]'::text, evidence_json text DEFAULT '[]'::text,
    candidate_scores_json text DEFAULT '{}'::text, conflict_status text DEFAULT ''::text,
    conflict_json text DEFAULT '{}'::text, first_seen_at text, last_seen_at text, miss_count integer DEFAULT 0,
    is_active integer DEFAULT 1, source_type text DEFAULT 'manual'::text, source_ref text DEFAULT ''::text,
    confidence real DEFAULT 1.0, last_confirmed_at text, last_observed_at text, confirmed_by text DEFAULT ''::text,
    address_space_id text, CONSTRAINT prefixes_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS protocol_peer_state (
    metric_type text NOT NULL, device_id text NOT NULL, peer text NOT NULL, object_name text, updated_at text NOT NULL,
    CONSTRAINT protocol_peer_state_pkey PRIMARY KEY (metric_type, device_id, peer)
);
CREATE TABLE IF NOT EXISTS rack_data_quality_issues (
    id text NOT NULL, entity_type text NOT NULL, entity_id text NOT NULL, issue_code text NOT NULL,
    severity text NOT NULL DEFAULT 'warning'::text, details_json jsonb NOT NULL DEFAULT '{}'::jsonb,
    "status" text NOT NULL DEFAULT 'open'::text, detected_at text NOT NULL, resolved_at text, resolved_by text,
    resolution_note text NOT NULL DEFAULT ''::text, CONSTRAINT rack_data_quality_issues_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS rack_devices (
    id text NOT NULL, name text NOT NULL, rack_id text NOT NULL, device_type_id text NOT NULL, start_u integer,
    "position" text NOT NULL DEFAULT 'front'::text, mount_kind text NOT NULL DEFAULT 'u_mount'::text, height_u integer,
    placement_status text NOT NULL DEFAULT 'unknown'::text,
    placement_source text NOT NULL DEFAULT 'legacy_rack_device'::text,
    dimension_status text NOT NULL DEFAULT 'unknown'::text, location_note text NOT NULL DEFAULT ''::text,
    model_key text NOT NULL DEFAULT ''::text, "status" text NOT NULL DEFAULT 'active'::text,
    serial_number text DEFAULT ''::text, asset_id text DEFAULT ''::text, created_at text NOT NULL,
    updated_at text NOT NULL, stack_member_id text, CONSTRAINT rack_devices_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS rack_location_backfill_records (
    rack_id text NOT NULL, site_id text NOT NULL, "status" text NOT NULL, location_id text,
    source_datacenter text NOT NULL DEFAULT ''::text, source_floor text NOT NULL DEFAULT ''::text,
    source_room text NOT NULL DEFAULT ''::text, reason text NOT NULL DEFAULT ''::text,
    updated_at text NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT rack_location_backfill_records_status_check CHECK ((status = ANY (ARRAY['mapped'::text, 'unassigned'::text, 'ambiguous'::text, 'manual_review'::text]))),
    CONSTRAINT rack_location_backfill_records_pkey PRIMARY KEY (rack_id)
);
CREATE TABLE IF NOT EXISTS rack_types (
    id text NOT NULL, name text NOT NULL, vendor text DEFAULT ''::text, model text DEFAULT ''::text,
    total_u integer NOT NULL DEFAULT 42, width_mm integer DEFAULT 600, depth_mm integer DEFAULT 1000,
    max_weight_kg integer DEFAULT 0, power_capacity_watts integer DEFAULT 0, allow_front_rear_mount integer DEFAULT 1,
    mount_policy text NOT NULL DEFAULT 'front_rear'::text, description text DEFAULT ''::text,
    created_at text DEFAULT CURRENT_TIMESTAMP, updated_at text DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT rack_types_pkey PRIMARY KEY (id), CONSTRAINT rack_types_name_key UNIQUE (name)
);
CREATE TABLE IF NOT EXISTS racks (
    id character varying(50) NOT NULL, site_id character varying(50) NOT NULL, rack_code character varying(50) NOT NULL,
    rack_name character varying(100) NOT NULL, name character varying(100) DEFAULT ''::character varying,
    datacenter character varying(100) DEFAULT ''::character varying,
    floor character varying(100) DEFAULT ''::character varying,
    room character varying(100) DEFAULT ''::character varying,
    "row" character varying(50) DEFAULT ''::character varying, room_name character varying(100),
    row_name character varying(50), total_u integer NOT NULL DEFAULT 42, used_u integer NOT NULL DEFAULT 0,
    available_u integer NOT NULL DEFAULT 42, power_capacity_w integer DEFAULT 5000,
    power_capacity_watts integer DEFAULT 0, current_power_w integer DEFAULT 0, power_utilization numeric(5,2) DEFAULT 0,
    max_weight_kg integer, current_weight_kg integer DEFAULT 0, cooling_zone character varying(50),
    "status" character varying(20) DEFAULT 'active'::character varying,
    placement_strategy character varying(20) DEFAULT 'bottom_first'::character varying,
    mount_policy character varying(20) NOT NULL DEFAULT 'front_rear'::character varying,
    layout_revision integer NOT NULL DEFAULT 1, remarks text, description text DEFAULT ''::text,
    created_at timestamp without time zone DEFAULT CURRENT_TIMESTAMP,
    updated_at timestamp without time zone DEFAULT CURRENT_TIMESTAMP,
    rack_type_id character varying(50) DEFAULT ''::character varying, width_mm integer DEFAULT 600,
    depth_mm integer DEFAULT 1000, allow_front_rear_mount integer DEFAULT 1, location_id text,
    mount_form text NOT NULL DEFAULT 'floor_standing'::text, ip_rating text NOT NULL DEFAULT ''::text,
    CONSTRAINT racks_pkey PRIMARY KEY (id), CONSTRAINT racks_rack_code_key UNIQUE (rack_code),
    CONSTRAINT racks_site_id_rack_code_key UNIQUE (site_id, rack_code)
);
CREATE TABLE IF NOT EXISTS reconciliation_actions (
    id text NOT NULL, finding_id text NOT NULL, action_type text NOT NULL,
    "status" text NOT NULL DEFAULT 'pending'::text, requested_by text NOT NULL, approved_by text,
    payload_json text DEFAULT '{}'::text, result_json text DEFAULT '{}'::text, error_message text DEFAULT ''::text,
    created_at text NOT NULL, applied_at text, CONSTRAINT reconciliation_actions_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS reconciliation_findings (
    id text NOT NULL, run_id text NOT NULL, observation_id text, finding_type text NOT NULL,
    "status" text NOT NULL DEFAULT 'open'::text, risk_level text NOT NULL DEFAULT 'medium'::text, target_type text,
    target_id text, tenant_id text, site_id text, observed_json text DEFAULT '{}'::text,
    current_json text DEFAULT '{}'::text, proposed_json text DEFAULT '{}'::text, created_at text NOT NULL,
    updated_at text NOT NULL, resolved_at text, resolved_by text,
    CONSTRAINT reconciliation_findings_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS reconciliation_runs (
    id text NOT NULL, discovery_run_id text, "status" text NOT NULL DEFAULT 'open'::text,
    requested_by text DEFAULT 'system'::text, started_at text NOT NULL, completed_at text,
    total_findings integer DEFAULT 0, open_findings integer DEFAULT 0, summary_json text DEFAULT '{}'::text,
    CONSTRAINT reconciliation_runs_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS roles (
    id text NOT NULL, role_name text NOT NULL, description text DEFAULT ''::text,
    CONSTRAINT roles_pkey PRIMARY KEY (id), CONSTRAINT roles_role_name_key UNIQUE (role_name)
);
CREATE TABLE IF NOT EXISTS route_cache (
    id text NOT NULL, device_id text NOT NULL, vrf_name text NOT NULL DEFAULT 'default'::text, prefix text NOT NULL,
    mask text NOT NULL, next_hop text NOT NULL, protocol text NOT NULL, interface text NOT NULL DEFAULT ''::text,
    metric integer NOT NULL DEFAULT 0, last_update text NOT NULL, CONSTRAINT route_cache_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS route_table (
    id text NOT NULL, device_id text NOT NULL, vrf_name text NOT NULL DEFAULT 'default'::text,
    destination text NOT NULL, next_hop text NOT NULL DEFAULT ''::text,
    outgoing_interface text NOT NULL DEFAULT ''::text, protocol text NOT NULL DEFAULT 'static'::text,
    metric integer DEFAULT 0, preference integer DEFAULT 0, active integer DEFAULT 1, last_updated text NOT NULL,
    route_source text DEFAULT ''::text, age integer DEFAULT 0, tag integer DEFAULT 0, as_path text DEFAULT ''::text,
    community text DEFAULT ''::text, origin text DEFAULT ''::text, local_pref integer DEFAULT 0, med integer DEFAULT 0,
    CONSTRAINT route_table_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS routing_neighbors (
    id text NOT NULL, device_id text NOT NULL, protocol text NOT NULL, neighbor_id text DEFAULT ''::text,
    neighbor_ip text DEFAULT ''::text, local_ip text DEFAULT ''::text, local_interface text DEFAULT ''::text,
    vrf_name text NOT NULL DEFAULT 'default'::text, state text NOT NULL DEFAULT ''::text, uptime text DEFAULT ''::text,
    local_as integer DEFAULT 0, remote_as integer DEFAULT 0, area_id text DEFAULT ''::text, last_updated text NOT NULL,
    CONSTRAINT routing_neighbors_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS saved_config_searches (
    id text NOT NULL, owner_username text NOT NULL, name text NOT NULL, query_text text NOT NULL,
    search_type text NOT NULL DEFAULT 'AUTO'::text, search_scope text NOT NULL DEFAULT 'LATEST_VALID_RUNNING'::text,
    filters_json text NOT NULL DEFAULT '{}'::text, is_favorite integer NOT NULL DEFAULT 0, created_at text NOT NULL,
    updated_at text NOT NULL, last_used_at text NOT NULL DEFAULT ''::text,
    CONSTRAINT saved_config_searches_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS scheduled_job_authorization_grants (
    grant_id text NOT NULL, job_id text NOT NULL, version integer NOT NULL,
    "status" text NOT NULL DEFAULT 'active'::text, owner_id text NOT NULL, tenant_id text NOT NULL,
    template_version text NOT NULL DEFAULT ''::text, manifest_hash text NOT NULL, grant_json jsonb NOT NULL,
    valid_until timestamp with time zone NOT NULL, max_runs integer NOT NULL, used_runs integer NOT NULL DEFAULT 0,
    max_targets integer NOT NULL, ticket_source_type text NOT NULL, ticket_id text NOT NULL,
    ticket_number text NOT NULL DEFAULT ''::text, ticket_title text NOT NULL DEFAULT ''::text,
    change_order_id text NOT NULL DEFAULT ''::text, change_order_number text NOT NULL DEFAULT ''::text,
    created_by_id text NOT NULL, approved_by_id text NOT NULL DEFAULT ''::text,
    created_at timestamp with time zone NOT NULL DEFAULT now(), revoked_at timestamp with time zone,
    CONSTRAINT scheduled_job_authorization_grants_max_runs_check CHECK (((max_runs >= 1) AND (max_runs <= 10000))),
    CONSTRAINT scheduled_job_authorization_grants_max_targets_check CHECK (((max_targets >= 1) AND (max_targets <= 10000))),
    CONSTRAINT scheduled_job_authorization_grants_status_check CHECK ((status = ANY (ARRAY['active'::text, 'revoked'::text, 'expired'::text, 'exhausted'::text, 'superseded'::text]))),
    CONSTRAINT scheduled_job_authorization_grants_ticket_source_type_check CHECK ((ticket_source_type = ANY (ARRAY['incident'::text, 'service_request'::text]))),
    CONSTRAINT scheduled_job_authorization_grants_used_runs_check CHECK ((used_runs >= 0)),
    CONSTRAINT scheduled_job_authorization_grants_version_check CHECK ((version > 0)),
    CONSTRAINT scheduled_job_authorization_grants_pkey PRIMARY KEY (grant_id),
    CONSTRAINT scheduled_job_authorization_grants_job_id_version_key UNIQUE (job_id, version)
);
CREATE TABLE IF NOT EXISTS scheduled_job_runs (
    run_id text NOT NULL, run_key text NOT NULL, job_id text NOT NULL, job_name text NOT NULL DEFAULT ''::text,
    job_type text NOT NULL DEFAULT ''::text, action_type text NOT NULL DEFAULT ''::text, trigger_type text NOT NULL,
    scheduled_for timestamp with time zone NOT NULL, grant_id text, grant_version integer NOT NULL DEFAULT 0,
    snapshot_hash text NOT NULL DEFAULT ''::text, ticket_source_type text NOT NULL DEFAULT ''::text,
    ticket_id text NOT NULL DEFAULT ''::text, ticket_number text NOT NULL DEFAULT ''::text,
    ticket_title text NOT NULL DEFAULT ''::text, change_order_id text NOT NULL DEFAULT ''::text,
    change_order_number text NOT NULL DEFAULT ''::text, owner_id text NOT NULL DEFAULT ''::text,
    tenant_id text NOT NULL DEFAULT ''::text, "status" text NOT NULL DEFAULT 'queued'::text,
    started_at timestamp with time zone, finished_at timestamp with time zone, target_count integer NOT NULL DEFAULT 0,
    success_count integer NOT NULL DEFAULT 0, failed_count integer NOT NULL DEFAULT 0,
    error_code text NOT NULL DEFAULT ''::text, error_summary text NOT NULL DEFAULT ''::text,
    execution_id text NOT NULL DEFAULT ''::text, resolved_from_status text NOT NULL DEFAULT ''::text,
    resolved_outcome text NOT NULL DEFAULT ''::text, resolved_by_id text NOT NULL DEFAULT ''::text,
    resolved_by_username text NOT NULL DEFAULT ''::text, resolved_at timestamp with time zone,
    resolution_note text NOT NULL DEFAULT ''::text, created_at timestamp with time zone NOT NULL DEFAULT now(),
    updated_at timestamp with time zone NOT NULL DEFAULT now(),
    CONSTRAINT scheduled_job_runs_failed_count_check CHECK ((failed_count >= 0)),
    CONSTRAINT scheduled_job_runs_status_check CHECK ((status = ANY (ARRAY['queued'::text, 'running'::text, 'succeeded'::text, 'failed'::text, 'partial_failure'::text, 'unknown'::text, 'denied'::text, 'skipped'::text]))),
    CONSTRAINT scheduled_job_runs_success_count_check CHECK ((success_count >= 0)),
    CONSTRAINT scheduled_job_runs_target_count_check CHECK ((target_count >= 0)),
    CONSTRAINT scheduled_job_runs_trigger_type_check CHECK ((trigger_type = ANY (ARRAY['cron'::text, 'once'::text]))),
    CONSTRAINT scheduled_job_runs_pkey PRIMARY KEY (run_id), CONSTRAINT scheduled_job_runs_run_key_key UNIQUE (run_key)
);
CREATE TABLE IF NOT EXISTS scheduled_jobs (
    id text NOT NULL, name text NOT NULL, job_type text NOT NULL DEFAULT 'cron'::text,
    action_type text NOT NULL DEFAULT 'command'::text, cron_expr text DEFAULT ''::text,
    scheduled_at text DEFAULT ''::text, device_scope text NOT NULL DEFAULT 'all'::text,
    device_filter text DEFAULT ''::text, commands text DEFAULT ''::text, script_id text DEFAULT ''::text,
    is_config integer DEFAULT 0, config_reason text DEFAULT ''::text, enabled integer DEFAULT 1,
    "status" text NOT NULL DEFAULT 'pending'::text, approved_by text DEFAULT ''::text,
    approved_at text DEFAULT ''::text, last_run_at text DEFAULT ''::text, last_run_status text DEFAULT ''::text,
    run_count integer DEFAULT 0, use_admin_creds integer DEFAULT 0, created_by text DEFAULT 'system'::text,
    created_at text NOT NULL, updated_at text NOT NULL, created_by_id text NOT NULL DEFAULT ''::text,
    tenant_id text NOT NULL DEFAULT ''::text, script_sha256 text NOT NULL DEFAULT ''::text,
    authorization_manifest_hash text NOT NULL DEFAULT ''::text, authorization_mode text NOT NULL DEFAULT 'legacy'::text,
    updated_by text NOT NULL DEFAULT ''::text, current_authorization_grant_id text NOT NULL DEFAULT ''::text,
    deleted_at timestamp with time zone, CONSTRAINT scheduled_jobs_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS scheduler_locks (
    lock_name text NOT NULL, owner_token text NOT NULL, locked_at timestamp with time zone NOT NULL,
    expires_at timestamp with time zone NOT NULL, CONSTRAINT scheduler_locks_pkey PRIMARY KEY (lock_name)
);
CREATE TABLE IF NOT EXISTS scripts (
    id text NOT NULL, name text, content text, description text, platform text, category text DEFAULT 'custom'::text,
    script_type text DEFAULT 'shell'::text, author text DEFAULT 'admin'::text, version text DEFAULT 'v1.0.0'::text,
    "status" text DEFAULT 'released'::text, submitter_id text DEFAULT ''::text, submitter_name text DEFAULT ''::text,
    approver_id text DEFAULT ''::text, approver_username text DEFAULT ''::text, rejected_reason text DEFAULT ''::text,
    created_at text, updated_at text, parent_script_id text DEFAULT ''::text, script_family text DEFAULT ''::text,
    is_latest integer DEFAULT 1, created_by_id text NOT NULL DEFAULT ''::text,
    tenant_id text NOT NULL DEFAULT 'tenant-default'::text, approved_by_id text NOT NULL DEFAULT ''::text,
    content_sha256 text NOT NULL DEFAULT ''::text, CONSTRAINT scripts_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS service_catalog_items (
    id text NOT NULL, tenant_id text NOT NULL, item_key text NOT NULL, name text NOT NULL,
    description text NOT NULL DEFAULT ''::text, current_version integer NOT NULL DEFAULT 0,
    active boolean NOT NULL DEFAULT false, created_by_id text NOT NULL DEFAULT ''::text,
    created_by_username text NOT NULL DEFAULT ''::text, created_at timestamp with time zone NOT NULL DEFAULT now(),
    updated_at timestamp with time zone NOT NULL DEFAULT now(), CONSTRAINT service_catalog_items_pkey PRIMARY KEY (id),
    CONSTRAINT service_catalog_items_tenant_id_item_key_key UNIQUE (tenant_id, item_key)
);
CREATE TABLE IF NOT EXISTS service_catalog_versions (
    id text NOT NULL, catalog_item_id text NOT NULL, version integer NOT NULL,
    request_schema_json jsonb NOT NULL DEFAULT '{"fields": []}'::jsonb,
    requires_approval boolean NOT NULL DEFAULT false, assignment_group_id text, approval_group_id text,
    fulfillment_instructions text NOT NULL DEFAULT ''::text, acceptance_criteria text NOT NULL DEFAULT ''::text,
    sla_policy_version_id text, published_by_id text NOT NULL DEFAULT ''::text,
    published_by_username text NOT NULL DEFAULT ''::text, published_at timestamp with time zone NOT NULL DEFAULT now(),
    CONSTRAINT service_catalog_versions_check CHECK (((NOT requires_approval) OR (approval_group_id IS NOT NULL))),
    CONSTRAINT service_catalog_versions_pkey PRIMARY KEY (id),
    CONSTRAINT service_catalog_versions_catalog_item_id_version_key UNIQUE (catalog_item_id, version)
);
CREATE TABLE IF NOT EXISTS service_request_change_order_links (
    id text NOT NULL, service_request_id text NOT NULL, change_order_id text NOT NULL,
    linked_by_id text NOT NULL DEFAULT ''::text, linked_by_username text NOT NULL DEFAULT ''::text,
    created_at timestamp with time zone NOT NULL DEFAULT now(),
    CONSTRAINT service_request_change_order_links_pkey PRIMARY KEY (id),
    CONSTRAINT service_request_change_order__service_request_id_change_ord_key UNIQUE (service_request_id, change_order_id)
);
CREATE TABLE IF NOT EXISTS service_request_events (
    id text NOT NULL, request_id text NOT NULL, event_type text NOT NULL, actor_id text NOT NULL DEFAULT ''::text,
    actor_username text NOT NULL DEFAULT ''::text, summary text NOT NULL DEFAULT ''::text,
    evidence_json jsonb NOT NULL DEFAULT 'null'::jsonb, details_json jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at timestamp with time zone NOT NULL DEFAULT now(), CONSTRAINT service_request_events_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS service_requests (
    id text NOT NULL, request_number text NOT NULL, catalog_item_id text NOT NULL, catalog_version_id text NOT NULL,
    tenant_id text NOT NULL, title text NOT NULL, priority text NOT NULL DEFAULT 'P3'::text,
    "status" text NOT NULL DEFAULT 'submitted'::text, requester_id text NOT NULL,
    requester_username text NOT NULL DEFAULT ''::text, assignment_group_id text, assignee_id text,
    assignee_username text NOT NULL DEFAULT ''::text, approval_group_id text,
    details_json jsonb NOT NULL DEFAULT '{}'::jsonb, catalog_snapshot_json jsonb NOT NULL,
    delivery_summary text NOT NULL DEFAULT ''::text, delivery_evidence_json jsonb NOT NULL DEFAULT 'null'::jsonb,
    created_at timestamp with time zone NOT NULL DEFAULT now(),
    updated_at timestamp with time zone NOT NULL DEFAULT now(), completed_at timestamp with time zone,
    CONSTRAINT service_requests_priority_check CHECK ((priority = ANY (ARRAY['P1'::text, 'P2'::text, 'P3'::text, 'P4'::text]))),
    CONSTRAINT service_requests_status_check CHECK ((status = ANY (ARRAY['submitted'::text, 'pending_approval'::text, 'accepted'::text, 'in_progress'::text, 'waiting_external'::text, 'pending_confirmation'::text, 'completed'::text, 'rejected'::text, 'cancelled'::text]))),
    CONSTRAINT service_requests_pkey PRIMARY KEY (id),
    CONSTRAINT service_requests_request_number_key UNIQUE (request_number)
);
CREATE TABLE IF NOT EXISTS sessions (
    token text NOT NULL, user_id text NOT NULL, username text NOT NULL, role text NOT NULL, created_at real NOT NULL, last_active_at double precision,
    CONSTRAINT sessions_pkey PRIMARY KEY (token)
);
CREATE TABLE IF NOT EXISTS sites (
    id text NOT NULL, site_code text NOT NULL, site_name text NOT NULL, country text DEFAULT ''::text,
    state_province text DEFAULT ''::text, city text DEFAULT ''::text, district text DEFAULT ''::text,
    contact_name text DEFAULT ''::text, contact_phone text DEFAULT ''::text, contact_email text DEFAULT ''::text,
    timezone text DEFAULT 'Asia/Shanghai'::text, address text DEFAULT ''::text, "status" text DEFAULT 'active'::text,
    tenant_id text, created_at text DEFAULT CURRENT_TIMESTAMP, updated_at text DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT sites_pkey PRIMARY KEY (id), CONSTRAINT sites_site_code_key UNIQUE (site_code)
);
CREATE TABLE IF NOT EXISTS snmp_device_discoveries (
    device_id text NOT NULL, vendor text NOT NULL DEFAULT ''::text, platform text NOT NULL DEFAULT ''::text,
    model text NOT NULL DEFAULT ''::text, software_version text NOT NULL DEFAULT ''::text,
    sys_object_id text NOT NULL DEFAULT ''::text, sys_descr text NOT NULL DEFAULT ''::text,
    sys_name text NOT NULL DEFAULT ''::text, "status" text NOT NULL DEFAULT 'pending'::text,
    reason text NOT NULL DEFAULT ''::text, rule_version text NOT NULL DEFAULT ''::text,
    identity_json text NOT NULL DEFAULT '{}'::text, metrics_json text NOT NULL DEFAULT '{}'::text,
    interface_json text NOT NULL DEFAULT '{}'::text, exporter_json text NOT NULL DEFAULT '{}'::text, observed_at text,
    updated_at text NOT NULL, CONSTRAINT snmp_device_discoveries_pkey PRIMARY KEY (device_id)
);
CREATE TABLE IF NOT EXISTS snmp_hardware_capabilities (
    device_id text NOT NULL, tenant_id text, asset_id text, source_type text NOT NULL, component_class text NOT NULL,
    last_status text NOT NULL, coverage_complete boolean NOT NULL DEFAULT false,
    active_sensor_count integer NOT NULL DEFAULT 0, last_discovered_count integer NOT NULL DEFAULT 0,
    rule_version text NOT NULL DEFAULT ''::text, discovery_version text NOT NULL DEFAULT ''::text,
    artifact_version text NOT NULL DEFAULT ''::text, last_run_id text NOT NULL DEFAULT ''::text,
    last_attempt_at timestamp with time zone NOT NULL, last_success_at timestamp with time zone,
    reason_code text NOT NULL DEFAULT ''::text, reason text NOT NULL DEFAULT ''::text,
    updated_at timestamp with time zone NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT snmp_hardware_capabilities_active_sensor_count_check CHECK ((active_sensor_count >= 0)),
    CONSTRAINT snmp_hardware_capabilities_last_discovered_count_check CHECK ((last_discovered_count >= 0)),
    CONSTRAINT snmp_hardware_capabilities_last_status_check CHECK ((last_status = ANY (ARRAY['success'::text, 'partial'::text, 'failed'::text, 'unsupported'::text, 'not_found'::text]))),
    CONSTRAINT snmp_hardware_capabilities_pkey PRIMARY KEY (device_id, source_type, component_class)
);
CREATE TABLE IF NOT EXISTS snmp_hardware_discovery_runs (
    attempt_id text NOT NULL, run_id text NOT NULL, device_id text NOT NULL, tenant_id text, asset_id text,
    source_type text NOT NULL, component_class text NOT NULL, "status" text NOT NULL,
    coverage_complete boolean NOT NULL DEFAULT false, discovered_count integer NOT NULL DEFAULT 0,
    rule_version text NOT NULL DEFAULT ''::text, discovery_version text NOT NULL DEFAULT ''::text,
    artifact_version text NOT NULL DEFAULT ''::text, reason_code text NOT NULL DEFAULT ''::text,
    reason text NOT NULL DEFAULT ''::text, started_at timestamp with time zone NOT NULL,
    finished_at timestamp with time zone NOT NULL,
    created_at timestamp with time zone NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT snmp_hardware_discovery_runs_discovered_count_check CHECK ((discovered_count >= 0)),
    CONSTRAINT snmp_hardware_discovery_runs_status_check CHECK ((status = ANY (ARRAY['success'::text, 'partial'::text, 'failed'::text, 'unsupported'::text, 'not_found'::text]))),
    CONSTRAINT snmp_hardware_discovery_runs_pkey PRIMARY KEY (attempt_id),
    CONSTRAINT snmp_hardware_discovery_runs_run_id_device_id_source_type_c_key UNIQUE (run_id, device_id, source_type, component_class)
);
CREATE TABLE IF NOT EXISTS snmp_hardware_sensors (
    sensor_id text NOT NULL, tenant_id text, asset_id text, device_id text NOT NULL, sensor_key text NOT NULL,
    source_type text NOT NULL, source_id text NOT NULL DEFAULT ''::text, component_class text NOT NULL,
    measurement_type text NOT NULL, series_variant text NOT NULL DEFAULT ''::text,
    index_json jsonb NOT NULL DEFAULT '[]'::jsonb, index_labels_json jsonb NOT NULL DEFAULT '{}'::jsonb,
    oid text DEFAULT ''::text, unit text NOT NULL DEFAULT ''::text, scale double precision NOT NULL DEFAULT 1,
    value_offset double precision NOT NULL DEFAULT 0, states_json jsonb NOT NULL DEFAULT '{}'::jsonb,
    thresholds_json jsonb NOT NULL DEFAULT '{}'::jsonb, metadata_json jsonb NOT NULL DEFAULT '{}'::jsonb,
    sensor_name text NOT NULL DEFAULT ''::text, entity_name text NOT NULL DEFAULT ''::text,
    group_name text NOT NULL DEFAULT ''::text, rule_version text NOT NULL DEFAULT ''::text,
    discovery_status text NOT NULL DEFAULT 'present'::text, lifecycle_status text NOT NULL DEFAULT 'active'::text,
    missing_success_count integer NOT NULL DEFAULT 0, last_missing_run_id text NOT NULL DEFAULT ''::text,
    enabled boolean NOT NULL DEFAULT true, last_value double precision, last_raw_value text,
    last_quality text NOT NULL DEFAULT 'missing'::text, first_seen timestamp with time zone NOT NULL,
    last_seen timestamp with time zone NOT NULL, last_success timestamp with time zone,
    last_run_id text NOT NULL DEFAULT ''::text, created_at timestamp with time zone NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at timestamp with time zone NOT NULL DEFAULT CURRENT_TIMESTAMP,
    data_origin text NOT NULL DEFAULT 'legacy_snmp'::text, native_instance_id text, native_device_id text,
    native_entity_id text, last_sample_at timestamp with time zone,
    CONSTRAINT snmp_hardware_sensors_discovery_status_check CHECK ((discovery_status = ANY (ARRAY['present'::text, 'not_present'::text]))),
    CONSTRAINT snmp_hardware_sensors_last_quality_check CHECK ((last_quality = ANY (ARRAY['good'::text, 'missing'::text, 'invalid'::text, 'stale'::text, 'unsupported_mapping'::text]))),
    CONSTRAINT snmp_hardware_sensors_lifecycle_status_check CHECK ((lifecycle_status = ANY (ARRAY['active'::text, 'pending_retirement'::text, 'retired'::text]))),
    CONSTRAINT snmp_hardware_sensors_missing_success_count_check CHECK ((missing_success_count >= 0)),
    CONSTRAINT snmp_hardware_sensors_pkey PRIMARY KEY (sensor_id),
    CONSTRAINT snmp_hardware_sensors_device_id_sensor_key_key UNIQUE (device_id, sensor_key),
    CONSTRAINT snmp_hardware_sensors_device_id_source_type_component_class_key UNIQUE (device_id, source_type, component_class, measurement_type, index_json, series_variant)
);
CREATE TABLE IF NOT EXISTS snmp_interface_counter_samples (
    device_id text NOT NULL, profile_id text NOT NULL, config_hash text NOT NULL DEFAULT ''::text,
    values_json text NOT NULL DEFAULT '{}'::text, sampled_at text NOT NULL, device_uptime_cs bigint,
    updated_at text NOT NULL, CONSTRAINT snmp_interface_counter_samples_pkey PRIMARY KEY (device_id, profile_id)
);
CREATE TABLE IF NOT EXISTS snmp_librenms_rules (
    id text NOT NULL, os_key text NOT NULL, vendor text NOT NULL DEFAULT ''::text,
    platform text NOT NULL DEFAULT ''::text, display_name text NOT NULL DEFAULT ''::text,
    detection_json text NOT NULL DEFAULT '{}'::text, oid_candidates_json text NOT NULL DEFAULT '[]'::text,
    source_path text NOT NULL DEFAULT ''::text, source_commit text NOT NULL DEFAULT ''::text,
    rule_status text NOT NULL DEFAULT 'active'::text, generated_at text NOT NULL, updated_at text NOT NULL,
    CONSTRAINT snmp_librenms_rules_pkey PRIMARY KEY (id),
    CONSTRAINT snmp_librenms_rules_os_key_source_commit_key UNIQUE (os_key, source_commit)
);
CREATE TABLE IF NOT EXISTS snmp_metric_counter_samples (
    device_id text NOT NULL, profile_id text NOT NULL, metric_name text NOT NULL, oid text NOT NULL,
    config_hash text NOT NULL DEFAULT ''::text, counter_bits integer NOT NULL,
    values_json text NOT NULL DEFAULT '{}'::text, sampled_at text NOT NULL, device_uptime_cs bigint,
    updated_at text NOT NULL,
    CONSTRAINT snmp_metric_counter_samples_pkey PRIMARY KEY (device_id, profile_id, metric_name)
);
CREATE TABLE IF NOT EXISTS snmp_metric_profiles (
    id text NOT NULL, vendor_key text NOT NULL, vendor_name text NOT NULL DEFAULT ''::text, model_key text NOT NULL,
    model_name text NOT NULL DEFAULT ''::text, cpu_oid text NOT NULL DEFAULT ''::text,
    memory_oid text NOT NULL DEFAULT ''::text, created_at text NOT NULL, updated_at text NOT NULL,
    updated_by text NOT NULL DEFAULT ''::text, template_name text NOT NULL DEFAULT ''::text,
    "source" text NOT NULL DEFAULT 'custom'::text, official_preset_id text NOT NULL DEFAULT ''::text,
    verification_status text NOT NULL DEFAULT 'unverified'::text, last_test_at text,
    last_test_device_id text NOT NULL DEFAULT ''::text, last_test_message text NOT NULL DEFAULT ''::text,
    cpu_config_json text NOT NULL DEFAULT '{}'::text, memory_config_json text NOT NULL DEFAULT '{}'::text,
    metric_definitions_json text NOT NULL DEFAULT '{}'::text, interface_config_json text NOT NULL DEFAULT '{}'::text,
    interface_verification_status text NOT NULL DEFAULT 'unverified'::text, interface_last_test_at text,
    interface_last_test_device_id text NOT NULL DEFAULT ''::text,
    interface_last_test_message text NOT NULL DEFAULT ''::text, platform_key text NOT NULL DEFAULT ''::text,
    platform_scope_json text NOT NULL DEFAULT '[]'::text, model_pattern text NOT NULL DEFAULT ''::text,
    software_version_scope_json text NOT NULL DEFAULT '[]'::text, min_version text NOT NULL DEFAULT ''::text,
    max_version text NOT NULL DEFAULT ''::text, excluded_versions_json text NOT NULL DEFAULT '[]'::text,
    scope_priority integer NOT NULL DEFAULT 0, CONSTRAINT snmp_metric_profiles_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS snmp_mib_import_items (
    id text NOT NULL, run_id text NOT NULL, source_id text NOT NULL DEFAULT ''::text, relative_path text NOT NULL,
    vendor_key text NOT NULL DEFAULT ''::text, vendor_name text NOT NULL DEFAULT ''::text,
    filename text NOT NULL DEFAULT ''::text, sha256 text NOT NULL DEFAULT ''::text,
    file_size integer NOT NULL DEFAULT 0, raw_file_path text NOT NULL DEFAULT ''::text,
    "status" text NOT NULL DEFAULT 'pending'::text, mib_id text NOT NULL DEFAULT ''::text,
    module_name text NOT NULL DEFAULT ''::text, node_count integer NOT NULL DEFAULT 0,
    error text NOT NULL DEFAULT ''::text, created_at text NOT NULL, updated_at text NOT NULL,
    CONSTRAINT snmp_mib_import_items_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS snmp_mib_import_runs (
    id text NOT NULL, source_id text NOT NULL DEFAULT ''::text, source_type text NOT NULL DEFAULT 'librenms'::text,
    source_commit text NOT NULL DEFAULT ''::text, source_path text NOT NULL DEFAULT ''::text,
    parser_version text NOT NULL DEFAULT ''::text, "status" text NOT NULL DEFAULT 'running'::text,
    total_files integer NOT NULL DEFAULT 0, processed_files integer NOT NULL DEFAULT 0,
    imported_files integer NOT NULL DEFAULT 0, updated_files integer NOT NULL DEFAULT 0,
    skipped_files integer NOT NULL DEFAULT 0, failed_files integer NOT NULL DEFAULT 0,
    duplicate_files integer NOT NULL DEFAULT 0, zero_node_files integer NOT NULL DEFAULT 0,
    total_nodes integer NOT NULL DEFAULT 0, current_path text NOT NULL DEFAULT ''::text,
    error text NOT NULL DEFAULT ''::text, started_at text NOT NULL, completed_at text NOT NULL DEFAULT ''::text,
    created_at text NOT NULL, updated_at text NOT NULL, CONSTRAINT snmp_mib_import_runs_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS snmp_mib_nodes (
    id text NOT NULL, mib_id text NOT NULL, node_name text NOT NULL, oid text NOT NULL,
    parent_oid text NOT NULL DEFAULT ''::text, syntax_type text NOT NULL DEFAULT ''::text,
    access_type text NOT NULL DEFAULT ''::text, "status" text NOT NULL DEFAULT 'current'::text,
    description text NOT NULL DEFAULT ''::text, created_at text NOT NULL,
    CONSTRAINT snmp_mib_nodes_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS snmp_mib_sources (
    id text NOT NULL, source_type text NOT NULL DEFAULT 'librenms'::text, source_name text NOT NULL,
    source_commit text NOT NULL DEFAULT ''::text, root_path text NOT NULL DEFAULT ''::text,
    manifest_path text NOT NULL DEFAULT ''::text, file_count integer NOT NULL DEFAULT 0,
    "status" text NOT NULL DEFAULT 'ready'::text, error text NOT NULL DEFAULT ''::text, created_at text NOT NULL,
    updated_at text NOT NULL, CONSTRAINT snmp_mib_sources_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS snmp_mibs (
    id text NOT NULL, name text NOT NULL, vendor text NOT NULL DEFAULT 'General'::text, filename text NOT NULL,
    file_size integer NOT NULL DEFAULT 0, node_count integer NOT NULL DEFAULT 0,
    source_type text NOT NULL DEFAULT 'user_upload'::text, description text NOT NULL DEFAULT ''::text,
    content_text text NOT NULL DEFAULT ''::text, created_at text NOT NULL, updated_at text NOT NULL,
    source_id text NOT NULL DEFAULT ''::text, source_commit text NOT NULL DEFAULT ''::text,
    relative_path text NOT NULL DEFAULT ''::text, raw_file_path text NOT NULL DEFAULT ''::text,
    sha256 text NOT NULL DEFAULT ''::text, parse_status text NOT NULL DEFAULT 'legacy'::text,
    parse_error text NOT NULL DEFAULT ''::text, parser_version text NOT NULL DEFAULT 'legacy'::text,
    module_oid text NOT NULL DEFAULT ''::text, import_run_id text NOT NULL DEFAULT ''::text,
    is_active integer NOT NULL DEFAULT 1, CONSTRAINT snmp_mibs_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS snmp_module_variants (
    id text NOT NULL, module_id text NOT NULL, variant_key text NOT NULL, display_name text NOT NULL,
    generator_config_version text NOT NULL DEFAULT ''::text, generated_config_version text NOT NULL DEFAULT ''::text,
    max_repetitions integer NOT NULL DEFAULT 25, retries integer NOT NULL DEFAULT 2,
    request_timeout_ms integer NOT NULL DEFAULT 45000, scrape_timeout_ms integer NOT NULL DEFAULT 45000,
    supported_models text NOT NULL DEFAULT '[]'::text, supported_version_scope text NOT NULL DEFAULT '[]'::text,
    verified_models text NOT NULL DEFAULT '[]'::text, verified_versions text NOT NULL DEFAULT '[]'::text,
    mib_bundle_id text NOT NULL DEFAULT ''::text, mib_hash text NOT NULL DEFAULT ''::text,
    generator_version text NOT NULL DEFAULT ''::text, generator_config_hash text NOT NULL DEFAULT ''::text,
    generated_output_hash text NOT NULL DEFAULT ''::text, "status" text NOT NULL DEFAULT 'DRAFT'::text,
    enabled integer NOT NULL DEFAULT 1, created_at text NOT NULL, updated_at text NOT NULL,
    oid_config_json text NOT NULL DEFAULT '{}'::text, supported_platforms text NOT NULL DEFAULT '[]'::text,
    CONSTRAINT snmp_module_variants_pkey PRIMARY KEY (id),
    CONSTRAINT snmp_module_variants_variant_key_key UNIQUE (variant_key)
);
CREATE TABLE IF NOT EXISTS snmp_modules (
    id text NOT NULL, module_key text NOT NULL, display_name text NOT NULL, vendor text NOT NULL DEFAULT ''::text,
    cli_platform text NOT NULL DEFAULT ''::text, feature_domain text NOT NULL DEFAULT ''::text,
    description text NOT NULL DEFAULT ''::text, metric_group text NOT NULL DEFAULT ''::text,
    walk_fingerprint text NOT NULL DEFAULT ''::text, enabled integer NOT NULL DEFAULT 1,
    built_in integer NOT NULL DEFAULT 0, created_at text NOT NULL, updated_at text NOT NULL,
    CONSTRAINT snmp_modules_pkey PRIMARY KEY (id), CONSTRAINT snmp_modules_module_key_key UNIQUE (module_key)
);
CREATE TABLE IF NOT EXISTS spatial_change_log (
    id text NOT NULL, tenant_id text NOT NULL DEFAULT 'tenant-default'::text, site_id text NOT NULL,
    entity_type text NOT NULL, entity_id text NOT NULL, actor_id text NOT NULL DEFAULT ''::text, "action" text NOT NULL,
    before_json text NOT NULL DEFAULT '{}'::text, after_json text NOT NULL DEFAULT '{}'::text,
    revision integer NOT NULL DEFAULT 1, occurred_at text NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT spatial_change_log_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS spatial_layout_items (
    id text NOT NULL, plan_id text NOT NULL, item_type text NOT NULL, label text NOT NULL DEFAULT ''::text,
    rack_id text, asset_id text, odf_frame_id text, anchor_location_id text, x_m double precision NOT NULL DEFAULT 0.0,
    y_m double precision NOT NULL DEFAULT 0.0, z_m double precision NOT NULL DEFAULT 0.0,
    width_m double precision NOT NULL, depth_m double precision NOT NULL, height_m double precision NOT NULL,
    rotation_deg double precision NOT NULL DEFAULT 0.0, mount_surface text NOT NULL DEFAULT 'floor'::text,
    is_authoritative integer NOT NULL DEFAULT 1, metadata_json text NOT NULL DEFAULT '{}'::text,
    revision integer NOT NULL DEFAULT 1, created_at text NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at text NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT ck_spatial_layout_items_item_type CHECK ((item_type = ANY (ARRAY['rack'::text, 'odf'::text, 'crac'::text, 'pdu'::text, 'ups'::text, 'battery'::text, 'column'::text, 'door'::text, 'wall'::text, 'fire'::text, 'console'::text, 'hotspot'::text, 'asset'::text, 'fiber_tray'::text]))),
    CONSTRAINT spatial_layout_items_depth_m_check CHECK ((depth_m > (0)::double precision)),
    CONSTRAINT spatial_layout_items_height_m_check CHECK ((height_m > (0)::double precision)),
    CONSTRAINT spatial_layout_items_is_authoritative_check CHECK ((is_authoritative = ANY (ARRAY[0, 1]))),
    CONSTRAINT spatial_layout_items_mount_surface_check CHECK ((mount_surface = ANY (ARRAY['floor'::text, 'wall'::text, 'pillar'::text, 'ceiling'::text, 'rack_mounted'::text]))),
    CONSTRAINT spatial_layout_items_width_m_check CHECK ((width_m > (0)::double precision)),
    CONSTRAINT spatial_layout_items_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS spatial_plans (
    id text NOT NULL, tenant_id text NOT NULL DEFAULT 'tenant-default'::text, site_id text NOT NULL, location_id text,
    plan_kind text NOT NULL DEFAULT 'room'::text, name text NOT NULL, width_m double precision NOT NULL,
    depth_m double precision NOT NULL, origin_x_m double precision NOT NULL DEFAULT 0.0,
    origin_y_m double precision NOT NULL DEFAULT 0.0, axis_convention text NOT NULL DEFAULT 'right_forward_up'::text,
    meters_per_px double precision, rotation_deg double precision NOT NULL DEFAULT 0.0,
    background_storage_key text NOT NULL DEFAULT ''::text, background_width_px integer, background_height_px integer,
    calibration_revision integer NOT NULL DEFAULT 1, revision integer NOT NULL DEFAULT 1,
    created_at text NOT NULL DEFAULT CURRENT_TIMESTAMP, updated_at text NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT spatial_plans_background_height_px_check CHECK (((background_height_px IS NULL) OR (background_height_px > 0))),
    CONSTRAINT spatial_plans_background_width_px_check CHECK (((background_width_px IS NULL) OR (background_width_px > 0))),
    CONSTRAINT spatial_plans_depth_m_check CHECK ((depth_m > (0)::double precision)),
    CONSTRAINT spatial_plans_meters_per_px_check CHECK (((meters_per_px IS NULL) OR (meters_per_px > (0)::double precision))),
    CONSTRAINT spatial_plans_plan_kind_check CHECK ((plan_kind = ANY (ARRAY['room'::text, 'floor'::text, 'campus'::text]))),
    CONSTRAINT spatial_plans_width_m_check CHECK ((width_m > (0)::double precision)),
    CONSTRAINT spatial_plans_pkey PRIMARY KEY (id), CONSTRAINT spatial_plans_location_id_key UNIQUE (location_id)
);
CREATE TABLE IF NOT EXISTS storage_provider_configs (
    id text NOT NULL, name text NOT NULL, backend text NOT NULL DEFAULT 's3'::text, endpoint_url text NOT NULL,
    bucket text NOT NULL, region text NOT NULL DEFAULT 'us-east-1'::text,
    access_key_id_encrypted text NOT NULL DEFAULT ''::text, secret_access_key_encrypted text NOT NULL DEFAULT ''::text,
    force_path_style boolean NOT NULL DEFAULT true, verify_tls boolean NOT NULL DEFAULT true,
    is_default boolean NOT NULL DEFAULT false, notes text NOT NULL DEFAULT ''::text, created_at text NOT NULL,
    updated_at text NOT NULL, CONSTRAINT storage_provider_configs_backend_chk CHECK ((backend = 's3'::text)),
    CONSTRAINT storage_provider_configs_bucket_chk CHECK ((btrim(bucket) <> ''::text)),
    CONSTRAINT storage_provider_configs_endpoint_chk CHECK ((btrim(endpoint_url) <> ''::text)),
    CONSTRAINT storage_provider_configs_pkey PRIMARY KEY (id),
    CONSTRAINT storage_provider_configs_name_key UNIQUE (name)
);
CREATE TABLE IF NOT EXISTS storage_usage_bindings (
    purpose text NOT NULL, provider_mode text NOT NULL DEFAULT 'default'::text, provider_id text, bucket_override text,
    key_prefix text NOT NULL DEFAULT ''::text, updated_at text NOT NULL,
    CONSTRAINT storage_usage_bindings_mode_chk CHECK ((provider_mode = ANY (ARRAY['default'::text, 'environment'::text, 'profile'::text]))),
    CONSTRAINT storage_usage_bindings_prefix_chk CHECK (((btrim(key_prefix) = ''::text) OR ((key_prefix !~~* '/%'::text) AND (POSITION(('..'::text) IN (key_prefix)) = 0)))),
    CONSTRAINT storage_usage_bindings_profile_chk CHECK (((provider_mode <> 'profile'::text) OR (provider_id IS NOT NULL))),
    CONSTRAINT storage_usage_bindings_pkey PRIMARY KEY (purpose)
);
CREATE TABLE IF NOT EXISTS system_settings (
    "key" text NOT NULL, "value" text NOT NULL DEFAULT ''::text, updated_at text,
    CONSTRAINT system_settings_pkey PRIMARY KEY (key)
);
CREATE TABLE IF NOT EXISTS tag_assignment_history (
    id text NOT NULL, resource_type text NOT NULL, resource_id text NOT NULL, tag_id text NOT NULL,
    "action" text NOT NULL, source_type text NOT NULL DEFAULT 'manual'::text, rule_id text DEFAULT ''::text,
    operator text DEFAULT ''::text, reason text DEFAULT ''::text, occurred_at text DEFAULT ''::text,
    CONSTRAINT tag_assignment_history_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS tag_assignments (
    resource_type text NOT NULL, resource_id text NOT NULL, tag_id text NOT NULL,
    source_type text NOT NULL DEFAULT 'manual'::text, rule_id text DEFAULT ''::text,
    inherited_from_type text DEFAULT ''::text, inherited_from_id text DEFAULT ''::text,
    expires_at text DEFAULT ''::text, created_at text DEFAULT ''::text, created_by text DEFAULT ''::text,
    CONSTRAINT tag_assignments_pkey PRIMARY KEY (resource_type, resource_id, tag_id)
);
CREATE TABLE IF NOT EXISTS tag_categories (
    code text NOT NULL, label text NOT NULL, label_zh text DEFAULT ''::text, description text DEFAULT ''::text,
    exclusive integer DEFAULT 0, sort_order integer DEFAULT 0, is_system integer DEFAULT 0, is_active integer DEFAULT 1,
    CONSTRAINT tag_categories_pkey PRIMARY KEY (code)
);
CREATE TABLE IF NOT EXISTS tag_definitions (
    id text NOT NULL, category text NOT NULL, code text NOT NULL, label text NOT NULL, label_zh text DEFAULT ''::text,
    color text DEFAULT ''::text, icon text DEFAULT ''::text, description text DEFAULT ''::text,
    resource_types text DEFAULT '["device"]'::text, exclusive_group text DEFAULT ''::text, priority integer DEFAULT 0,
    source_type text NOT NULL DEFAULT 'manual'::text, is_system integer DEFAULT 0, is_active integer DEFAULT 1,
    sort_order integer DEFAULT 0, built_in integer DEFAULT 0, created_at text DEFAULT ''::text,
    updated_at text DEFAULT ''::text, CONSTRAINT tag_definitions_pkey PRIMARY KEY (id),
    CONSTRAINT tag_definitions_code_key UNIQUE (code)
);
CREATE TABLE IF NOT EXISTS telemetry_collectors (
    id text NOT NULL, code text NOT NULL, name text NOT NULL, collector_type text NOT NULL DEFAULT 'LOCAL'::text,
    "status" text NOT NULL DEFAULT 'UNKNOWN'::text, enabled boolean NOT NULL DEFAULT true,
    management_address text NOT NULL DEFAULT ''::text, device_limit integer NOT NULL DEFAULT 50,
    series_limit integer NOT NULL DEFAULT 25000, samples_per_second_limit double precision NOT NULL DEFAULT 5000,
    message_bytes_limit bigint NOT NULL DEFAULT 4194304,
    queue_bytes_limit bigint NOT NULL DEFAULT '17179869184'::bigint,
    receiver_config_bytes_limit bigint NOT NULL DEFAULT 8388608,
    created_at text NOT NULL DEFAULT to_char((CURRENT_TIMESTAMP AT TIME ZONE 'UTC'::text), 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'::text),
    updated_at text NOT NULL DEFAULT to_char((CURRENT_TIMESTAMP AT TIME ZONE 'UTC'::text), 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'::text),
    CONSTRAINT telemetry_collectors_collector_type_check CHECK ((collector_type = ANY (ARRAY['LOCAL'::text, 'REMOTE'::text]))),
    CONSTRAINT telemetry_collectors_device_limit_check CHECK ((device_limit > 0)),
    CONSTRAINT telemetry_collectors_message_bytes_limit_check CHECK ((message_bytes_limit > 0)),
    CONSTRAINT telemetry_collectors_queue_bytes_limit_check CHECK ((queue_bytes_limit > 0)),
    CONSTRAINT telemetry_collectors_receiver_config_bytes_limit_check CHECK ((receiver_config_bytes_limit > 0)),
    CONSTRAINT telemetry_collectors_samples_per_second_limit_check CHECK ((samples_per_second_limit > (0)::double precision)),
    CONSTRAINT telemetry_collectors_series_limit_check CHECK ((series_limit > 0)),
    CONSTRAINT telemetry_collectors_pkey PRIMARY KEY (id), CONSTRAINT telemetry_collectors_code_key UNIQUE (code)
);
CREATE TABLE IF NOT EXISTS telemetry_config_jobs (
    id text NOT NULL, tenant_id text NOT NULL, collector_id text NOT NULL, device_config_id text, subscription_id text,
    "action" text NOT NULL, desired_version integer NOT NULL, idempotency_key text NOT NULL,
    state text NOT NULL DEFAULT 'QUEUED'::text, attempt integer NOT NULL DEFAULT 0,
    lease_owner text NOT NULL DEFAULT ''::text, lease_expires_at text, next_retry_at text,
    error_code text NOT NULL DEFAULT ''::text,
    created_at text NOT NULL DEFAULT to_char((CURRENT_TIMESTAMP AT TIME ZONE 'UTC'::text), 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'::text),
    updated_at text NOT NULL DEFAULT to_char((CURRENT_TIMESTAMP AT TIME ZONE 'UTC'::text), 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'::text),
    CONSTRAINT ck_telemetry_config_jobs_target CHECK (((device_config_id IS NOT NULL) OR (subscription_id IS NOT NULL))),
    CONSTRAINT telemetry_config_jobs_action_check CHECK ((action = ANY (ARRAY['PUBLISH'::text, 'ENABLE'::text, 'DISABLE'::text, 'DELETE'::text, 'RETRY'::text, 'ROLLBACK'::text]))),
    CONSTRAINT telemetry_config_jobs_attempt_check CHECK ((attempt >= 0)),
    CONSTRAINT telemetry_config_jobs_desired_version_check CHECK ((desired_version > 0)),
    CONSTRAINT telemetry_config_jobs_idempotency_key_check CHECK ((btrim(idempotency_key) <> ''::text)),
    CONSTRAINT telemetry_config_jobs_state_check CHECK ((state = ANY (ARRAY['QUEUED'::text, 'RUNNING'::text, 'SUCCEEDED'::text, 'FAILED'::text, 'CANCELLED'::text]))),
    CONSTRAINT telemetry_config_jobs_pkey PRIMARY KEY (id),
    CONSTRAINT uq_telemetry_config_jobs_tenant_idempotency UNIQUE (tenant_id, idempotency_key)
);
CREATE TABLE IF NOT EXISTS telemetry_device_configs (
    id text NOT NULL, tenant_id text NOT NULL, asset_id text NOT NULL, device_id text NOT NULL,
    device_source_address text, collector_id text NOT NULL, profile_id text NOT NULL, credential_id text,
    tls_profile_id text, allowed_sources jsonb NOT NULL DEFAULT '[]'::jsonb, enabled boolean NOT NULL DEFAULT false,
    revision integer NOT NULL DEFAULT 1,
    created_at text NOT NULL DEFAULT to_char((CURRENT_TIMESTAMP AT TIME ZONE 'UTC'::text), 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'::text),
    updated_at text NOT NULL DEFAULT to_char((CURRENT_TIMESTAMP AT TIME ZONE 'UTC'::text), 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'::text),
    CONSTRAINT telemetry_device_configs_allowed_sources_check CHECK ((jsonb_typeof(allowed_sources) = 'array'::text)),
    CONSTRAINT telemetry_device_configs_revision_check CHECK ((revision > 0)),
    CONSTRAINT telemetry_device_configs_pkey PRIMARY KEY (id),
    CONSTRAINT uq_telemetry_device_configs_id_tenant UNIQUE (id, tenant_id),
    CONSTRAINT uq_telemetry_device_configs_tenant_device UNIQUE (tenant_id, device_id)
);
CREATE TABLE IF NOT EXISTS telemetry_protocol_profiles (
    id text NOT NULL, profile_key text NOT NULL, vendor text NOT NULL, platform text NOT NULL DEFAULT ''::text,
    model_scope text NOT NULL DEFAULT ''::text, version_scope text NOT NULL DEFAULT ''::text, adapter_key text NOT NULL,
    encoding text NOT NULL, auth_mode text NOT NULL DEFAULT 'unknown'::text,
    required_proto_version text NOT NULL DEFAULT ''::text, min_interval_seconds integer,
    official_sources jsonb NOT NULL DEFAULT '[]'::jsonb, support_status text NOT NULL DEFAULT 'UNKNOWN'::text,
    is_system boolean NOT NULL DEFAULT true,
    created_at text NOT NULL DEFAULT to_char((CURRENT_TIMESTAMP AT TIME ZONE 'UTC'::text), 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'::text),
    updated_at text NOT NULL DEFAULT to_char((CURRENT_TIMESTAMP AT TIME ZONE 'UTC'::text), 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'::text),
    CONSTRAINT telemetry_protocol_profiles_min_interval_seconds_check CHECK ((min_interval_seconds > 0)),
    CONSTRAINT telemetry_protocol_profiles_official_sources_check CHECK ((jsonb_typeof(official_sources) = 'array'::text)),
    CONSTRAINT telemetry_protocol_profiles_support_status_check CHECK ((support_status = ANY (ARRAY['DOCUMENTED'::text, 'SAMPLE_VERIFIED'::text, 'DEVICE_VERIFIED'::text, 'UNSUPPORTED'::text, 'UNKNOWN'::text]))),
    CONSTRAINT telemetry_protocol_profiles_pkey PRIMARY KEY (id),
    CONSTRAINT telemetry_protocol_profiles_profile_key_key UNIQUE (profile_key)
);
CREATE TABLE IF NOT EXISTS telemetry_subscription_runtime (
    subscription_id text NOT NULL, tenant_id text NOT NULL, owner_id text NOT NULL DEFAULT ''::text,
    owner_epoch bigint NOT NULL DEFAULT 0, lease_expires_at text, applied_version integer,
    connection_state text NOT NULL DEFAULT 'DISABLED'::text, data_state text NOT NULL DEFAULT 'NO_DATA'::text,
    last_received_at text, last_valid_at text, clock_skew_ms bigint, active_series bigint NOT NULL DEFAULT 0,
    sample_rate double precision NOT NULL DEFAULT 0, queue_depth bigint NOT NULL DEFAULT 0,
    dropped_samples bigint NOT NULL DEFAULT 0, reconnect_count bigint NOT NULL DEFAULT 0,
    error_code text NOT NULL DEFAULT ''::text,
    updated_at text NOT NULL DEFAULT to_char((CURRENT_TIMESTAMP AT TIME ZONE 'UTC'::text), 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'::text),
    CONSTRAINT telemetry_subscription_runtime_active_series_check CHECK ((active_series >= 0)),
    CONSTRAINT telemetry_subscription_runtime_connection_state_check CHECK ((connection_state = ANY (ARRAY['DISABLED'::text, 'AWAITING_DEVICE'::text, 'CONNECTING'::text, 'CONNECTED'::text, 'ERROR'::text]))),
    CONSTRAINT telemetry_subscription_runtime_data_state_check CHECK ((data_state = ANY (ARRAY['NO_DATA'::text, 'FRESH'::text, 'PARTIAL'::text, 'STALE'::text, 'INVALID'::text]))),
    CONSTRAINT telemetry_subscription_runtime_dropped_samples_check CHECK ((dropped_samples >= 0)),
    CONSTRAINT telemetry_subscription_runtime_owner_epoch_check CHECK ((owner_epoch >= 0)),
    CONSTRAINT telemetry_subscription_runtime_queue_depth_check CHECK ((queue_depth >= 0)),
    CONSTRAINT telemetry_subscription_runtime_reconnect_count_check CHECK ((reconnect_count >= 0)),
    CONSTRAINT telemetry_subscription_runtime_sample_rate_check CHECK ((sample_rate >= (0)::double precision)),
    CONSTRAINT telemetry_subscription_runtime_pkey PRIMARY KEY (subscription_id),
    CONSTRAINT uq_telemetry_subscription_runtime_subscription_tenant UNIQUE (subscription_id, tenant_id)
);
CREATE TABLE IF NOT EXISTS telemetry_subscription_templates (
    id text NOT NULL, tenant_id text NOT NULL, profile_id text NOT NULL, template_key text NOT NULL,
    version integer NOT NULL, metric_mappings jsonb NOT NULL DEFAULT '[]'::jsonb,
    estimated_series integer NOT NULL DEFAULT 0, default_interval_seconds integer NOT NULL,
    "status" text NOT NULL DEFAULT 'DRAFT'::text,
    created_at text NOT NULL DEFAULT to_char((CURRENT_TIMESTAMP AT TIME ZONE 'UTC'::text), 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'::text),
    updated_at text NOT NULL DEFAULT to_char((CURRENT_TIMESTAMP AT TIME ZONE 'UTC'::text), 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'::text),
    CONSTRAINT telemetry_subscription_templates_default_interval_seconds_check CHECK ((default_interval_seconds > 0)),
    CONSTRAINT telemetry_subscription_templates_estimated_series_check CHECK ((estimated_series >= 0)),
    CONSTRAINT telemetry_subscription_templates_metric_mappings_check CHECK ((jsonb_typeof(metric_mappings) = 'array'::text)),
    CONSTRAINT telemetry_subscription_templates_status_check CHECK ((status = ANY (ARRAY['DRAFT'::text, 'PUBLISHED'::text, 'RETIRED'::text]))),
    CONSTRAINT telemetry_subscription_templates_version_check CHECK ((version > 0)),
    CONSTRAINT telemetry_subscription_templates_pkey PRIMARY KEY (id),
    CONSTRAINT uq_telemetry_templates_id_tenant UNIQUE (id, tenant_id),
    CONSTRAINT uq_telemetry_templates_id_tenant_version UNIQUE (id, tenant_id, version),
    CONSTRAINT uq_telemetry_templates_tenant_key_version UNIQUE (tenant_id, template_key, version)
);
CREATE TABLE IF NOT EXISTS telemetry_subscriptions (
    id text NOT NULL, tenant_id text NOT NULL, config_id text NOT NULL, name text NOT NULL, template_id text NOT NULL,
    template_version integer NOT NULL, interval_seconds integer NOT NULL,
    path_filters jsonb NOT NULL DEFAULT '[]'::jsonb, reserved_series integer NOT NULL DEFAULT 0,
    reserved_sample_rate double precision NOT NULL DEFAULT 0, desired_enabled boolean NOT NULL DEFAULT false,
    revision integer NOT NULL DEFAULT 1,
    created_at text NOT NULL DEFAULT to_char((CURRENT_TIMESTAMP AT TIME ZONE 'UTC'::text), 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'::text),
    updated_at text NOT NULL DEFAULT to_char((CURRENT_TIMESTAMP AT TIME ZONE 'UTC'::text), 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'::text),
    deleted_at text, CONSTRAINT telemetry_subscriptions_interval_seconds_check CHECK ((interval_seconds > 0)),
    CONSTRAINT telemetry_subscriptions_name_check CHECK ((btrim(name) <> ''::text)),
    CONSTRAINT telemetry_subscriptions_path_filters_check CHECK ((jsonb_typeof(path_filters) = 'array'::text)),
    CONSTRAINT telemetry_subscriptions_reserved_sample_rate_check CHECK ((reserved_sample_rate >= (0)::double precision)),
    CONSTRAINT telemetry_subscriptions_reserved_series_check CHECK ((reserved_series >= 0)),
    CONSTRAINT telemetry_subscriptions_revision_check CHECK ((revision > 0)),
    CONSTRAINT telemetry_subscriptions_template_version_check CHECK ((template_version > 0)),
    CONSTRAINT telemetry_subscriptions_pkey PRIMARY KEY (id),
    CONSTRAINT uq_telemetry_subscriptions_id_tenant UNIQUE (id, tenant_id)
);
CREATE TABLE IF NOT EXISTS telemetry_tls_profiles (
    id text NOT NULL, tenant_id text NOT NULL, name text NOT NULL, ca_certificate_ref text NOT NULL DEFAULT ''::text,
    client_certificate_ref text NOT NULL DEFAULT ''::text, encrypted_private_key_ref text NOT NULL DEFAULT ''::text,
    fingerprint text NOT NULL DEFAULT ''::text, valid_from text, valid_until text, version integer NOT NULL DEFAULT 1,
    "status" text NOT NULL DEFAULT 'ACTIVE'::text,
    created_at text NOT NULL DEFAULT to_char((CURRENT_TIMESTAMP AT TIME ZONE 'UTC'::text), 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'::text),
    updated_at text NOT NULL DEFAULT to_char((CURRENT_TIMESTAMP AT TIME ZONE 'UTC'::text), 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'::text),
    CONSTRAINT telemetry_tls_profiles_name_check CHECK ((btrim(name) <> ''::text)),
    CONSTRAINT telemetry_tls_profiles_status_check CHECK ((status = ANY (ARRAY['ACTIVE'::text, 'ROTATION_PENDING'::text, 'EXPIRED'::text, 'REVOKED'::text]))),
    CONSTRAINT telemetry_tls_profiles_version_check CHECK ((version > 0)),
    CONSTRAINT telemetry_tls_profiles_pkey PRIMARY KEY (id),
    CONSTRAINT uq_telemetry_tls_profiles_id_tenant UNIQUE (id, tenant_id)
);
CREATE TABLE IF NOT EXISTS templates (
    id text NOT NULL, name text, "type" text, category text, vendor text, content text, rollback text, last_used text,
    description text DEFAULT ''::text, platform_family text DEFAULT ''::text, software_version text DEFAULT ''::text,
    official_reference text DEFAULT ''::text, validation_status text DEFAULT 'draft'::text, code text DEFAULT ''::text,
    source_type text DEFAULT 'custom'::text, risk_level text DEFAULT 'low'::text, "status" text DEFAULT 'draft'::text,
    current_version text DEFAULT '1.0'::text, is_official integer DEFAULT 0, created_by text DEFAULT ''::text,
    created_at text DEFAULT ''::text, updated_at text DEFAULT ''::text, variable_schema_json text DEFAULT '[]'::text,
    example_values_json text DEFAULT '{}'::text, usage_notes text DEFAULT ''::text, risk_notes text DEFAULT ''::text,
    tags_json text DEFAULT '[]'::text, favorite_count integer DEFAULT 0, use_count integer DEFAULT 0,
    quality_score integer DEFAULT 0, CONSTRAINT templates_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS tenants (
    id text NOT NULL, name text NOT NULL, description text DEFAULT ''::text, CONSTRAINT tenants_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS ticket_assignment_group_members (
    id text NOT NULL, group_id text NOT NULL, user_id text NOT NULL, username text NOT NULL DEFAULT ''::text,
    added_by_id text NOT NULL DEFAULT ''::text, added_by_username text NOT NULL DEFAULT ''::text,
    created_at timestamp with time zone NOT NULL DEFAULT now(),
    CONSTRAINT ticket_assignment_group_members_pkey PRIMARY KEY (id),
    CONSTRAINT ticket_assignment_group_members_group_id_user_id_key UNIQUE (group_id, user_id)
);
CREATE TABLE IF NOT EXISTS ticket_assignment_groups (
    id text NOT NULL, tenant_id text NOT NULL, name text NOT NULL, description text NOT NULL DEFAULT ''::text,
    created_by_id text NOT NULL DEFAULT ''::text, created_by_username text NOT NULL DEFAULT ''::text,
    created_at timestamp with time zone NOT NULL DEFAULT now(),
    updated_at timestamp with time zone NOT NULL DEFAULT now(),
    CONSTRAINT ticket_assignment_groups_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS ticket_notification_attempts (
    id text NOT NULL, outbox_id text NOT NULL, attempt_no integer NOT NULL, phase text NOT NULL,
    worker_id text NOT NULL DEFAULT ''::text, error_code text NOT NULL DEFAULT ''::text,
    created_at timestamp with time zone NOT NULL DEFAULT now(),
    CONSTRAINT ticket_notification_attempts_attempt_no_check CHECK ((attempt_no > 0)),
    CONSTRAINT ticket_notification_attempts_phase_check CHECK ((phase = ANY (ARRAY['started'::text, 'sent'::text, 'failed'::text, 'suppressed'::text]))),
    CONSTRAINT ticket_notification_attempts_pkey PRIMARY KEY (id),
    CONSTRAINT ticket_notification_attempts_outbox_id_attempt_no_phase_key UNIQUE (outbox_id, attempt_no, phase)
);
CREATE TABLE IF NOT EXISTS ticket_notification_outbox (
    id text NOT NULL, event_key text NOT NULL, source_type text NOT NULL, incident_ticket_id text,
    service_request_id text, tenant_id text NOT NULL, recipient_user_id text NOT NULL, payload_json jsonb NOT NULL,
    "status" text NOT NULL DEFAULT 'pending'::text, attempts integer NOT NULL DEFAULT 0,
    available_at timestamp with time zone NOT NULL DEFAULT now(), lease_owner text NOT NULL DEFAULT ''::text,
    lease_until timestamp with time zone, last_error text NOT NULL DEFAULT ''::text, sent_at timestamp with time zone,
    created_at timestamp with time zone NOT NULL DEFAULT now(),
    updated_at timestamp with time zone NOT NULL DEFAULT now(),
    CONSTRAINT ticket_notification_outbox_check CHECK ((((source_type = 'incident'::text) AND (incident_ticket_id IS NOT NULL) AND (service_request_id IS NULL)) OR ((source_type = 'service_request'::text) AND (service_request_id IS NOT NULL) AND (incident_ticket_id IS NULL)))),
    CONSTRAINT ticket_notification_outbox_source_type_check CHECK ((source_type = ANY (ARRAY['incident'::text, 'service_request'::text]))),
    CONSTRAINT ticket_notification_outbox_status_check CHECK ((status = ANY (ARRAY['pending'::text, 'sending'::text, 'sent'::text, 'failed'::text, 'suppressed'::text]))),
    CONSTRAINT ticket_notification_outbox_pkey PRIMARY KEY (id),
    CONSTRAINT ticket_notification_outbox_event_key_recipient_user_id_key UNIQUE (event_key, recipient_user_id)
);
CREATE TABLE IF NOT EXISTS ticket_sla_clocks (
    id text NOT NULL, source_type text NOT NULL, incident_ticket_id text, service_request_id text, kind text NOT NULL,
    policy_version_id text NOT NULL, tenant_id text NOT NULL, "status" text NOT NULL DEFAULT 'running'::text,
    started_at timestamp with time zone NOT NULL, running_since timestamp with time zone,
    deadline_at timestamp with time zone NOT NULL, remaining_work_seconds bigint NOT NULL,
    completed_at timestamp with time zone, warning_sent_at timestamp with time zone,
    created_at timestamp with time zone NOT NULL DEFAULT now(),
    updated_at timestamp with time zone NOT NULL DEFAULT now(),
    CONSTRAINT ticket_sla_clocks_check CHECK ((((source_type = 'incident'::text) AND (incident_ticket_id IS NOT NULL) AND (service_request_id IS NULL) AND (kind = ANY (ARRAY['response'::text, 'restore'::text]))) OR ((source_type = 'service_request'::text) AND (service_request_id IS NOT NULL) AND (incident_ticket_id IS NULL) AND (kind = ANY (ARRAY['response'::text, 'fulfillment'::text]))))),
    CONSTRAINT ticket_sla_clocks_kind_check CHECK ((kind = ANY (ARRAY['response'::text, 'restore'::text, 'fulfillment'::text]))),
    CONSTRAINT ticket_sla_clocks_remaining_work_seconds_check CHECK ((remaining_work_seconds >= 0)),
    CONSTRAINT ticket_sla_clocks_source_type_check CHECK ((source_type = ANY (ARRAY['incident'::text, 'service_request'::text]))),
    CONSTRAINT ticket_sla_clocks_status_check CHECK ((status = ANY (ARRAY['running'::text, 'paused'::text, 'met'::text, 'breached'::text, 'stopped'::text]))),
    CONSTRAINT ticket_sla_clocks_pkey PRIMARY KEY (id),
    CONSTRAINT ticket_sla_clocks_incident_ticket_id_kind_key UNIQUE (incident_ticket_id, kind),
    CONSTRAINT ticket_sla_clocks_service_request_id_kind_key UNIQUE (service_request_id, kind)
);
CREATE TABLE IF NOT EXISTS ticket_sla_events (
    id text NOT NULL, clock_id text NOT NULL, event_type text NOT NULL, actor_id text NOT NULL DEFAULT ''::text,
    actor_username text NOT NULL DEFAULT ''::text, details_json jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at timestamp with time zone NOT NULL DEFAULT now(), CONSTRAINT ticket_sla_events_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS ticket_sla_policies (
    id text NOT NULL, tenant_id text NOT NULL, name text NOT NULL, current_version integer NOT NULL DEFAULT 0,
    created_by_id text NOT NULL DEFAULT ''::text, created_by_username text NOT NULL DEFAULT ''::text,
    created_at timestamp with time zone NOT NULL DEFAULT now(),
    updated_at timestamp with time zone NOT NULL DEFAULT now(), CONSTRAINT ticket_sla_policies_pkey PRIMARY KEY (id),
    CONSTRAINT ticket_sla_policies_tenant_id_name_key UNIQUE (tenant_id, name)
);
CREATE TABLE IF NOT EXISTS ticket_sla_policy_assignments (
    tenant_id text NOT NULL, source_type text NOT NULL, priority text NOT NULL, policy_version_id text NOT NULL,
    updated_by_id text NOT NULL DEFAULT ''::text, updated_by_username text NOT NULL DEFAULT ''::text,
    updated_at timestamp with time zone NOT NULL DEFAULT now(),
    CONSTRAINT ticket_sla_policy_assignments_priority_check CHECK ((priority = ANY (ARRAY['P1'::text, 'P2'::text, 'P3'::text, 'P4'::text]))),
    CONSTRAINT ticket_sla_policy_assignments_source_type_check CHECK ((source_type = ANY (ARRAY['incident'::text, 'service_request'::text]))),
    CONSTRAINT ticket_sla_policy_assignments_pkey PRIMARY KEY (tenant_id, source_type, priority)
);
CREATE TABLE IF NOT EXISTS ticket_sla_policy_versions (
    id text NOT NULL, policy_id text NOT NULL, version integer NOT NULL, source_type text NOT NULL,
    priority text NOT NULL, response_target_minutes integer, restore_target_minutes integer,
    fulfillment_target_minutes integer, warning_before_minutes integer, calendar_version_id text NOT NULL,
    created_by_id text NOT NULL DEFAULT ''::text, created_by_username text NOT NULL DEFAULT ''::text,
    created_at timestamp with time zone NOT NULL DEFAULT now(),
    CONSTRAINT ticket_sla_policy_versions_check CHECK (((COALESCE(response_target_minutes, 0) > 0) OR (COALESCE(restore_target_minutes, 0) > 0) OR (COALESCE(fulfillment_target_minutes, 0) > 0))),
    CONSTRAINT ticket_sla_policy_versions_check1 CHECK ((((source_type = 'incident'::text) AND (fulfillment_target_minutes IS NULL)) OR ((source_type = 'service_request'::text) AND (restore_target_minutes IS NULL)))),
    CONSTRAINT ticket_sla_policy_versions_fulfillment_target_minutes_check CHECK (((fulfillment_target_minutes IS NULL) OR (fulfillment_target_minutes > 0))),
    CONSTRAINT ticket_sla_policy_versions_priority_check CHECK ((priority = ANY (ARRAY['P1'::text, 'P2'::text, 'P3'::text, 'P4'::text]))),
    CONSTRAINT ticket_sla_policy_versions_response_target_minutes_check CHECK (((response_target_minutes IS NULL) OR (response_target_minutes > 0))),
    CONSTRAINT ticket_sla_policy_versions_restore_target_minutes_check CHECK (((restore_target_minutes IS NULL) OR (restore_target_minutes > 0))),
    CONSTRAINT ticket_sla_policy_versions_source_type_check CHECK ((source_type = ANY (ARRAY['incident'::text, 'service_request'::text]))),
    CONSTRAINT ticket_sla_policy_versions_warning_before_minutes_check CHECK (((warning_before_minutes IS NULL) OR (warning_before_minutes > 0))),
    CONSTRAINT ticket_sla_policy_versions_pkey PRIMARY KEY (id),
    CONSTRAINT ticket_sla_policy_versions_policy_id_version_key UNIQUE (policy_id, version)
);
CREATE TABLE IF NOT EXISTS ticket_work_calendar_versions (
    id text NOT NULL, calendar_id text NOT NULL, version integer NOT NULL, timezone text NOT NULL,
    schedule_json jsonb NOT NULL, holidays_json jsonb NOT NULL DEFAULT '[]'::jsonb,
    created_by_id text NOT NULL DEFAULT ''::text, created_by_username text NOT NULL DEFAULT ''::text,
    created_at timestamp with time zone NOT NULL DEFAULT now(),
    CONSTRAINT ticket_work_calendar_versions_pkey PRIMARY KEY (id),
    CONSTRAINT ticket_work_calendar_versions_calendar_id_version_key UNIQUE (calendar_id, version)
);
CREATE TABLE IF NOT EXISTS ticket_work_calendars (
    id text NOT NULL, tenant_id text NOT NULL, name text NOT NULL, current_version integer NOT NULL DEFAULT 0,
    created_by_id text NOT NULL DEFAULT ''::text, created_by_username text NOT NULL DEFAULT ''::text,
    created_at timestamp with time zone NOT NULL DEFAULT now(),
    updated_at timestamp with time zone NOT NULL DEFAULT now(), CONSTRAINT ticket_work_calendars_pkey PRIMARY KEY (id),
    CONSTRAINT ticket_work_calendars_tenant_id_name_key UNIQUE (tenant_id, name)
);
CREATE TABLE IF NOT EXISTS topology_change_events (
    id text NOT NULL, tenant_id text NOT NULL, entity_type text NOT NULL, entity_id text NOT NULL,
    event_type text NOT NULL, before_json text, after_json text, "source" text NOT NULL, created_at text NOT NULL,
    CONSTRAINT topology_change_events_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS topology_device_icon_defaults (
    device_type text NOT NULL, icon_id text NOT NULL, updated_by text NOT NULL DEFAULT ''::text,
    updated_at text NOT NULL,
    CONSTRAINT topology_device_icon_defaults_device_type_check CHECK ((device_type = ANY (ARRAY['switch'::text, 'firewall'::text, 'router'::text, 'load_balancer'::text, 'waf'::text, 'vpn_gateway'::text, 'server'::text, 'wireless_ap'::text, 'wireless_controller'::text, 'wireless'::text, 'generic'::text]))),
    CONSTRAINT topology_device_icon_defaults_pkey PRIMARY KEY (device_type)
);
CREATE TABLE IF NOT EXISTS topology_device_icon_overrides (
    device_id text NOT NULL, device_type text NOT NULL, icon_id text NOT NULL,
    updated_by text NOT NULL DEFAULT ''::text, updated_at text NOT NULL,
    CONSTRAINT topology_device_icon_overrides_device_type_check CHECK ((device_type = ANY (ARRAY['switch'::text, 'firewall'::text, 'router'::text, 'load_balancer'::text, 'waf'::text, 'vpn_gateway'::text, 'server'::text, 'wireless_ap'::text, 'wireless_controller'::text, 'wireless'::text, 'generic'::text]))),
    CONSTRAINT topology_device_icon_overrides_pkey PRIMARY KEY (device_id)
);
CREATE TABLE IF NOT EXISTS topology_device_icons (
    id text NOT NULL, device_type text NOT NULL, name text NOT NULL, content_type text NOT NULL,
    storage_backend text NOT NULL, storage_config_id text, storage_bucket text NOT NULL DEFAULT ''::text,
    object_key text NOT NULL, object_size integer NOT NULL, object_sha256 text NOT NULL,
    created_by text NOT NULL DEFAULT ''::text, created_at text NOT NULL,
    CONSTRAINT topology_device_icons_content_type_check CHECK ((content_type = ANY (ARRAY['image/svg+xml'::text, 'image/png'::text]))),
    CONSTRAINT topology_device_icons_device_type_check CHECK ((device_type = ANY (ARRAY['switch'::text, 'firewall'::text, 'router'::text, 'load_balancer'::text, 'waf'::text, 'vpn_gateway'::text, 'server'::text, 'wireless_ap'::text, 'wireless_controller'::text, 'wireless'::text, 'generic'::text]))),
    CONSTRAINT topology_device_icons_name_check CHECK (((btrim(name) <> ''::text) AND (length(name) <= 80))),
    CONSTRAINT topology_device_icons_object_sha256_check CHECK ((length(object_sha256) = 64)),
    CONSTRAINT topology_device_icons_object_size_check CHECK (((object_size > 0) AND (object_size <= 4194304))),
    CONSTRAINT topology_device_icons_storage_backend_check CHECK ((storage_backend = ANY (ARRAY['local'::text, 's3'::text]))),
    CONSTRAINT topology_device_icons_pkey PRIMARY KEY (id),
    CONSTRAINT topology_device_icons_object_key_key UNIQUE (object_key)
);
CREATE TABLE IF NOT EXISTS topology_device_lldp_snapshots (
    device_id text NOT NULL, generation bigint NOT NULL DEFAULT 0, state text NOT NULL DEFAULT 'unknown'::text,
    snapshot_complete boolean NOT NULL DEFAULT false, observation_count integer NOT NULL DEFAULT 0,
    started_at timestamp with time zone, completed_at timestamp with time zone,
    action_version text NOT NULL DEFAULT ''::text, parser_version text NOT NULL DEFAULT ''::text,
    schema_version text NOT NULL DEFAULT ''::text, updated_at timestamp with time zone NOT NULL,
    CONSTRAINT topology_device_lldp_snapshots_generation_check CHECK ((generation >= 0)),
    CONSTRAINT topology_device_lldp_snapshots_observation_count_check CHECK ((observation_count >= 0)),
    CONSTRAINT topology_device_lldp_snapshots_state_check CHECK ((state = ANY (ARRAY['unknown'::text, 'collecting'::text, 'complete'::text, 'failed'::text]))),
    CONSTRAINT topology_device_lldp_snapshots_pkey PRIMARY KEY (device_id)
);
CREATE TABLE IF NOT EXISTS topology_discovery_run_devices (
    id text NOT NULL, run_id text NOT NULL, device_id text NOT NULL, hostname text DEFAULT ''::text,
    "status" text NOT NULL DEFAULT 'pending'::text, discovery_method text DEFAULT ''::text, started_at text,
    completed_at text, observations_count integer DEFAULT 0, matched_links_count integer DEFAULT 0,
    error_message text DEFAULT ''::text, error_code text DEFAULT ''::text, attempt_count integer DEFAULT 0,
    last_attempt_at text, CONSTRAINT topology_discovery_run_devices_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS topology_discovery_runs (
    id text NOT NULL, scope text NOT NULL DEFAULT 'full'::text, "status" text NOT NULL DEFAULT 'pending'::text,
    requested_by text DEFAULT 'system'::text, protocol_scope text DEFAULT 'lldp'::text, started_at text NOT NULL,
    completed_at text, total_devices integer DEFAULT 0, success_devices integer DEFAULT 0,
    failed_devices integer DEFAULT 0, total_observations integer DEFAULT 0, total_links integer DEFAULT 0,
    summary_json text DEFAULT '{}'::text, site_id text DEFAULT ''::text, scope_json text DEFAULT '{}'::text,
    cancel_requested integer DEFAULT 0, idempotency_key text DEFAULT ''::text, lease_owner text DEFAULT ''::text,
    lease_expires_at text, heartbeat_at text, attempt_count integer DEFAULT 0, max_attempts integer DEFAULT 2,
    timeout_seconds integer DEFAULT 300, last_error_code text DEFAULT ''::text,
    CONSTRAINT topology_discovery_runs_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS topology_edge_evidence (
    id text NOT NULL, edge_id text NOT NULL, source_type text NOT NULL, source_id text, protocol text,
    observation_json text NOT NULL DEFAULT '{}'::text, priority integer NOT NULL DEFAULT 0,
    confidence real NOT NULL DEFAULT 0, observed_at text NOT NULL, evidence_type text DEFAULT ''::text,
    source_device_id text DEFAULT ''::text, source_interface text DEFAULT ''::text, first_seen text, last_seen text,
    collector text DEFAULT ''::text, CONSTRAINT topology_edge_evidence_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS topology_edge_history (
    id text NOT NULL, tenant_id text NOT NULL DEFAULT 'tenant-default'::text, edge_id text NOT NULL,
    event_type text NOT NULL, before_json text, after_json text, "source" text NOT NULL DEFAULT 'system'::text,
    actor text NOT NULL DEFAULT 'system'::text, created_at text NOT NULL,
    CONSTRAINT topology_edge_history_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS topology_edges (
    id text NOT NULL, tenant_id text NOT NULL, source_node_id text NOT NULL, target_node_id text NOT NULL,
    source_interface text, target_interface text, relation_type text NOT NULL,
    direction text NOT NULL DEFAULT 'undirected'::text, existence text NOT NULL DEFAULT 'observed'::text,
    existence_confidence real NOT NULL DEFAULT 0, semantic_confidence real NOT NULL DEFAULT 0,
    "status" text NOT NULL DEFAULT 'active'::text, is_manual integer NOT NULL DEFAULT 0,
    metadata_json text NOT NULL DEFAULT '{}'::text, first_seen text, last_seen text, stale_at text,
    created_at text NOT NULL, updated_at text NOT NULL, manual_confirmed integer NOT NULL DEFAULT 0,
    semantic_relation text DEFAULT ''::text, CONSTRAINT topology_edges_pkey PRIMARY KEY (id),
    CONSTRAINT topology_edges_tenant_id_source_node_id_target_node_id_sour_key UNIQUE (tenant_id, source_node_id, target_node_id, source_interface, target_interface, relation_type)
);
CREATE TABLE IF NOT EXISTS topology_group_members (
    id text NOT NULL, tenant_id text NOT NULL DEFAULT 'tenant-default'::text, group_id text NOT NULL,
    node_id text NOT NULL, member_role text NOT NULL DEFAULT ''::text, "status" text NOT NULL DEFAULT 'active'::text,
    metadata_json text NOT NULL DEFAULT '{}'::text, first_seen text, last_seen text, created_at text NOT NULL,
    updated_at text NOT NULL, CONSTRAINT topology_group_members_pkey PRIMARY KEY (id),
    CONSTRAINT topology_group_members_tenant_id_group_id_node_id_key UNIQUE (tenant_id, group_id, node_id)
);
CREATE TABLE IF NOT EXISTS topology_groups (
    id text NOT NULL, tenant_id text NOT NULL DEFAULT 'tenant-default'::text, node_id text NOT NULL,
    group_type text NOT NULL, display_name text NOT NULL DEFAULT ''::text,
    "status" text NOT NULL DEFAULT 'active'::text, metadata_json text NOT NULL DEFAULT '{}'::text, first_seen text,
    last_seen text, created_at text NOT NULL, updated_at text NOT NULL,
    CONSTRAINT topology_groups_pkey PRIMARY KEY (id),
    CONSTRAINT topology_groups_tenant_id_node_id_key UNIQUE (tenant_id, node_id)
);
CREATE TABLE IF NOT EXISTS topology_history (
    id text NOT NULL, tenant_id text NOT NULL DEFAULT 'tenant-default'::text, entity_type text NOT NULL,
    entity_id text NOT NULL, event_type text NOT NULL, before_json text, after_json text,
    "source" text NOT NULL DEFAULT 'system'::text, actor text NOT NULL DEFAULT 'system'::text, created_at text NOT NULL,
    CONSTRAINT topology_history_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS topology_layouts (
    user_id text NOT NULL, layout_json text NOT NULL DEFAULT '{}'::text, updated_at text NOT NULL,
    CONSTRAINT topology_layouts_pkey PRIMARY KEY (user_id)
);
CREATE TABLE IF NOT EXISTS topology_links (
    id text NOT NULL, link_key text, source_device_id text, source_interface_id text, source_hostname text,
    source_port text, source_port_normalized text, target_device_id text, target_interface_id text,
    target_hostname text, target_port text, target_port_normalized text, discovery_source text DEFAULT 'lldp'::text,
    confidence real DEFAULT 0.0, "status" text DEFAULT 'up'::text, is_inferred integer DEFAULT 0,
    evidence_count integer DEFAULT 1, metadata_json text DEFAULT '{}'::text, created_at text, updated_at text,
    last_seen text, source_site_id text DEFAULT ''::text, target_site_id text DEFAULT ''::text,
    link_kind text NOT NULL DEFAULT 'physical'::text, source_aggregation_name text NOT NULL DEFAULT ''::text,
    target_aggregation_name text NOT NULL DEFAULT ''::text, aggregation_protocol text NOT NULL DEFAULT ''::text,
    member_count integer NOT NULL DEFAULT 0, active_member_count integer NOT NULL DEFAULT 0,
    aggregation_bandwidth_mbps real NOT NULL DEFAULT 0, members_json text NOT NULL DEFAULT '[]'::text,
    CONSTRAINT topology_links_pkey PRIMARY KEY (id), CONSTRAINT topology_links_link_key_key UNIQUE (link_key)
);
CREATE TABLE IF NOT EXISTS topology_nodes (
    id text NOT NULL, tenant_id text NOT NULL, node_type text NOT NULL, canonical_key text NOT NULL, display_name text,
    device_id text, site_id text, role_identity text, function text, zone text,
    "status" text NOT NULL DEFAULT 'active'::text, metadata_json text NOT NULL DEFAULT '{}'::text,
    layout_override_json text, first_seen text, last_seen text, created_at text NOT NULL, updated_at text NOT NULL,
    CONSTRAINT topology_nodes_pkey PRIMARY KEY (id),
    CONSTRAINT topology_nodes_tenant_id_canonical_key_key UNIQUE (tenant_id, canonical_key)
);
CREATE TABLE IF NOT EXISTS topology_observations (
    id text NOT NULL, source_device_id text NOT NULL, source_hostname text DEFAULT ''::text,
    source_port_raw text DEFAULT ''::text, source_port_normalized text DEFAULT ''::text,
    neighbor_name_raw text DEFAULT ''::text, neighbor_name_normalized text DEFAULT ''::text,
    neighbor_ip_address text DEFAULT ''::text, target_device_id text, target_hostname text DEFAULT ''::text,
    target_port_raw text DEFAULT ''::text, target_port_normalized text DEFAULT ''::text,
    protocol text NOT NULL DEFAULT 'lldp'::text, confidence real DEFAULT 0.5, "status" text DEFAULT 'active'::text,
    discovery_run_id text, raw_payload_json text DEFAULT '{}'::text, collected_at text NOT NULL,
    updated_at text NOT NULL, source_site_id text DEFAULT ''::text, match_method text DEFAULT ''::text,
    match_status text DEFAULT 'unmatched'::text, match_candidates_json text DEFAULT '[]'::text, first_seen_at text,
    last_seen_at text, miss_count integer DEFAULT 0, is_active integer DEFAULT 1,
    CONSTRAINT topology_observations_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS topology_protocol_observations (
    id text NOT NULL, tenant_id text NOT NULL DEFAULT 'tenant-default'::text, discovery_run_id text,
    source_device_id text NOT NULL, target_device_id text, target_identity text DEFAULT ''::text,
    target_ip text DEFAULT ''::text, source_interface text DEFAULT ''::text, target_interface text DEFAULT ''::text,
    protocol text NOT NULL, relation_type text NOT NULL DEFAULT 'UNKNOWN'::text,
    direction text NOT NULL DEFAULT 'undirected'::text, observation_json text NOT NULL DEFAULT '{}'::text,
    confidence real NOT NULL DEFAULT 0, "status" text NOT NULL DEFAULT 'active'::text, first_seen text NOT NULL,
    last_seen text NOT NULL, is_active integer NOT NULL DEFAULT 1, created_at text NOT NULL, updated_at text NOT NULL,
    CONSTRAINT topology_protocol_observations_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS topology_relations (
    id text NOT NULL, tenant_id text NOT NULL DEFAULT 'tenant-default'::text, edge_id text NOT NULL,
    relation_type text NOT NULL, semantic_relation text NOT NULL DEFAULT ''::text,
    direction text NOT NULL DEFAULT 'undirected'::text, existence_confidence real NOT NULL DEFAULT 0,
    semantic_confidence real NOT NULL DEFAULT 0, is_manual integer NOT NULL DEFAULT 0,
    "status" text NOT NULL DEFAULT 'active'::text, metadata_json text NOT NULL DEFAULT '{}'::text, first_seen text,
    last_seen text, created_at text NOT NULL, updated_at text NOT NULL,
    CONSTRAINT topology_relations_pkey PRIMARY KEY (id),
    CONSTRAINT topology_relations_tenant_id_edge_id_key UNIQUE (tenant_id, edge_id)
);
CREATE TABLE IF NOT EXISTS user_resource_scopes (
    id text NOT NULL, user_id text NOT NULL, resource_type text NOT NULL, scope_type text NOT NULL,
    scope_id text NOT NULL DEFAULT ''::text, actions_json text DEFAULT '[]'::text, created_at text NOT NULL,
    CONSTRAINT user_resource_scopes_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS users (
    id text NOT NULL, username text, password text, role text, "status" text, last_login text, avatar_url text,
    created_at text, group_name text DEFAULT ''::text, change_groups_json text DEFAULT '[]'::text,
    notification_channels text DEFAULT '{}'::text, preferred_language text DEFAULT 'zh'::text,
    role_profile text DEFAULT ''::text, fixed_pin text DEFAULT ''::text, display_name text DEFAULT ''::text,
    phone text DEFAULT ''::text, email text DEFAULT ''::text, role_id text DEFAULT ''::text,
    tenant_id text DEFAULT ''::text, scope_type text DEFAULT 'global'::text, scope_ids_json text DEFAULT '[]'::text,
    mfa_secret text DEFAULT ''::text, mfa_enabled integer DEFAULT 0, scope_mode text NOT NULL DEFAULT 'legacy'::text,
    ai_copilot_enabled integer NOT NULL DEFAULT 0, CONSTRAINT users_pkey PRIMARY KEY (id),
    CONSTRAINT users_username_key UNIQUE (username)
);
CREATE TABLE IF NOT EXISTS vlan_business_bindings (
    id text NOT NULL, site_id text NOT NULL DEFAULT ''::text, vrf_id text NOT NULL DEFAULT ''::text,
    vlan_id integer NOT NULL, business_system text NOT NULL, department text NOT NULL DEFAULT ''::text,
    owner text NOT NULL DEFAULT ''::text, business_level text NOT NULL DEFAULT 'P3'::text,
    "status" text NOT NULL DEFAULT 'active'::text, description text NOT NULL DEFAULT ''::text,
    created_at text NOT NULL DEFAULT ''::text, updated_at text NOT NULL DEFAULT ''::text,
    CONSTRAINT vlan_business_bindings_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS vlans (
    id text NOT NULL, vlan_id integer NOT NULL, name text NOT NULL, site_id text, "status" text DEFAULT 'active'::text,
    tenant_id text, discovery_source text DEFAULT 'manual'::text, first_discovered_at text, last_discovered_at text,
    discovery_run_id text DEFAULT ''::text, vlan_group_id text, CONSTRAINT vlans_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS vrfs (
    id text NOT NULL, vrf_name text NOT NULL, rd text DEFAULT ''::text, description text DEFAULT ''::text,
    tenant_id text, CONSTRAINT vrfs_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS wan_alert_event_audit (
    id text NOT NULL, event_id text NOT NULL, "action" text NOT NULL, actor_id text DEFAULT ''::text,
    actor_name text DEFAULT ''::text, before_json jsonb NOT NULL DEFAULT '{}'::jsonb,
    after_json jsonb NOT NULL DEFAULT '{}'::jsonb, created_at timestamp with time zone NOT NULL,
    CONSTRAINT wan_alert_event_audit_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS wan_alert_events (
    id text NOT NULL, event_key text NOT NULL, link_id text NOT NULL, metric text NOT NULL, severity text NOT NULL,
    "status" text NOT NULL DEFAULT 'firing'::text, title text NOT NULL, message text NOT NULL DEFAULT ''::text,
    metric_value numeric(16,3), threshold_value numeric(16,3), started_at timestamp with time zone NOT NULL,
    last_seen_at timestamp with time zone NOT NULL, recovered_at timestamp with time zone,
    details jsonb NOT NULL DEFAULT '{}'::jsonb, created_at timestamp with time zone NOT NULL,
    direction text DEFAULT ''::text, acknowledged_at text, acknowledged_by text DEFAULT ''::text, closed_at text,
    closed_by text DEFAULT ''::text, updated_at text, CONSTRAINT wan_alert_events_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS wan_alert_rules (
    id text NOT NULL, link_id text NOT NULL, metric text NOT NULL, severity text NOT NULL,
    threshold_value numeric(12,3), duration_sec integer NOT NULL, recovery_threshold numeric(12,3),
    recovery_duration_sec integer NOT NULL, enabled boolean NOT NULL DEFAULT true,
    created_at timestamp with time zone NOT NULL, updated_at timestamp with time zone NOT NULL,
    CONSTRAINT wan_alert_rules_pkey PRIMARY KEY (id), CONSTRAINT uq_wan_rule_link_metric UNIQUE (link_id, metric)
);
CREATE TABLE IF NOT EXISTS wan_baselines (
    id text NOT NULL, link_id text NOT NULL, direction text NOT NULL DEFAULT 'download'::text, weekday integer NOT NULL,
    hour integer NOT NULL, sample_count integer NOT NULL DEFAULT 0, median_bps bigint, p95_bps bigint,
    stddev_bps numeric, median_util_pct numeric(7,3), p95_util_pct numeric(7,3),
    window_days integer NOT NULL DEFAULT 30, "status" text NOT NULL DEFAULT 'ready'::text,
    calculated_at timestamp with time zone NOT NULL, CONSTRAINT wan_baselines_pkey PRIMARY KEY (id),
    CONSTRAINT wan_baselines_link_id_direction_weekday_hour_window_days_key UNIQUE (link_id, direction, weekday, hour, window_days)
);
CREATE TABLE IF NOT EXISTS wan_capacity_recommendations (
    id text NOT NULL, link_id text NOT NULL, "status" text NOT NULL DEFAULT 'observing'::text,
    recommendation text NOT NULL, confidence numeric(5,3), evidence_json jsonb NOT NULL DEFAULT '{}'::jsonb,
    period_start timestamp with time zone NOT NULL, period_end timestamp with time zone NOT NULL,
    reviewed_by text DEFAULT ''::text, reviewed_at timestamp with time zone,
    created_at timestamp with time zone NOT NULL, updated_at timestamp with time zone NOT NULL,
    CONSTRAINT wan_capacity_recommendations_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS wan_correlation_events (
    id text NOT NULL, correlation_group text NOT NULL, root_cause_code text NOT NULL,
    severity text NOT NULL DEFAULT 'info'::text, "status" text NOT NULL DEFAULT 'open'::text, confidence numeric(5,3),
    title text NOT NULL, summary text DEFAULT ''::text, scope_json jsonb NOT NULL DEFAULT '{}'::jsonb,
    rule_version text NOT NULL DEFAULT 'wan-correlation-v1'::text, starts_at timestamp with time zone NOT NULL,
    last_seen_at timestamp with time zone NOT NULL, resolved_at timestamp with time zone,
    created_at timestamp with time zone NOT NULL, updated_at timestamp with time zone NOT NULL,
    CONSTRAINT wan_correlation_events_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS wan_correlation_evidence (
    id text NOT NULL, event_id text NOT NULL, source_type text NOT NULL, source_id text DEFAULT ''::text,
    observed_at timestamp with time zone NOT NULL, metric text DEFAULT ''::text, metric_value numeric,
    details_json jsonb NOT NULL DEFAULT '{}'::jsonb, created_at timestamp with time zone NOT NULL,
    CONSTRAINT wan_correlation_evidence_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS wan_endpoint_samples (
    id text NOT NULL, tenant_id text NOT NULL, link_id text NOT NULL, side text NOT NULL, endpoint_id text NOT NULL,
    binding_version integer NOT NULL, measurement_binding_version integer NOT NULL, device_id text, interface_id text,
    if_index integer, counter_orientation text NOT NULL DEFAULT 'normal'::text,
    measurement_scope text NOT NULL DEFAULT 'shared_interface'::text, sampled_at timestamp with time zone NOT NULL,
    in_octets numeric(20,0), out_octets numeric(20,0), in_octets_hc numeric(20,0), out_octets_hc numeric(20,0),
    in_octets_32 bigint, out_octets_32 bigint, counter_width integer,
    counter_source text NOT NULL DEFAULT 'unknown'::text, counter_quality text NOT NULL DEFAULT 'unknown'::text,
    counter_discontinuity_time bigint, device_uptime_cs bigint, speed_mbps numeric(14,3), in_errors numeric(20,0),
    out_errors numeric(20,0), in_discards numeric(20,0), out_discards numeric(20,0), download_bps bigint,
    upload_bps bigint, download_util_pct numeric(7,3), upload_util_pct numeric(7,3),
    admin_status text NOT NULL DEFAULT 'unknown'::text, oper_status text NOT NULL DEFAULT 'unknown'::text,
    collection_status text NOT NULL DEFAULT 'unknown'::text, quality_flags jsonb NOT NULL DEFAULT '{}'::jsonb,
    collection_latency_ms integer, created_at timestamp with time zone NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT ck_wan_endpoint_samples_binding_version_m0361 CHECK ((binding_version >= 1)),
    CONSTRAINT ck_wan_endpoint_samples_counter_width_m0361 CHECK (((counter_width IS NULL) OR (counter_width = ANY (ARRAY[32, 64])))),
    CONSTRAINT ck_wan_endpoint_samples_measurement_binding_version_m0361 CHECK ((measurement_binding_version >= 1)),
    CONSTRAINT ck_wan_endpoint_samples_orientation_m0361 CHECK ((counter_orientation = ANY (ARRAY['normal'::text, 'reversed'::text]))),
    CONSTRAINT ck_wan_endpoint_samples_scope_m0361 CHECK ((measurement_scope = ANY (ARRAY['dedicated'::text, 'shared_interface'::text]))),
    CONSTRAINT ck_wan_endpoint_samples_side_m0361 CHECK ((side = ANY (ARRAY['A'::text, 'Z'::text]))),
    CONSTRAINT wan_endpoint_samples_pkey PRIMARY KEY (id),
    CONSTRAINT uq_wan_endpoint_samples_measurement_time_m0361 UNIQUE (tenant_id, link_id, side, endpoint_id, measurement_binding_version, sampled_at)
);
CREATE TABLE IF NOT EXISTS wan_line_probe_samples (
    id text NOT NULL, tenant_id text NOT NULL, link_id text NOT NULL, target_id text NOT NULL, context_id text NOT NULL,
    context_version text NOT NULL, configuration_version integer NOT NULL DEFAULT 1,
    policy_version integer NOT NULL DEFAULT 0, executor_id text NOT NULL DEFAULT ''::text, protocol text NOT NULL,
    route_mode text NOT NULL DEFAULT 'default'::text, source_ip text NOT NULL DEFAULT ''::text,
    path_status text NOT NULL DEFAULT 'unverified'::text, evidence_version text NOT NULL DEFAULT ''::text,
    path_evidence jsonb NOT NULL DEFAULT '{}'::jsonb, target_name text NOT NULL DEFAULT ''::text,
    target_host text NOT NULL DEFAULT ''::text, scheduled_at timestamp with time zone NOT NULL,
    started_at timestamp with time zone, finished_at timestamp with time zone,
    execution_status text NOT NULL DEFAULT 'completed'::text, success boolean,
    sla_eligible boolean NOT NULL DEFAULT false, latency_ms numeric, sent_count integer, received_count integer,
    packet_loss_percent numeric, rtt_jitter_ms numeric, error_type text NOT NULL DEFAULT ''::text,
    error_message text NOT NULL DEFAULT ''::text, resolved_ip text NOT NULL DEFAULT ''::text,
    result_json jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at timestamp with time zone NOT NULL DEFAULT clock_timestamp(),
    purpose text NOT NULL DEFAULT 'availability'::text, endpoint_id text NOT NULL DEFAULT ''::text,
    endpoint_version integer NOT NULL DEFAULT 1, measurement_binding_version integer NOT NULL DEFAULT 1,
    probe_scope text NOT NULL DEFAULT 'access_segment'::text, endpoint_side text NOT NULL DEFAULT 'A'::text,
    executor_type text NOT NULL DEFAULT 'platform'::text, source_interface_id text NOT NULL DEFAULT ''::text,
    vrf_name text NOT NULL DEFAULT ''::text, binding_configuration_version integer NOT NULL DEFAULT 1,
    executor_registry_version text NOT NULL DEFAULT '1'::text,
    target_address_family text NOT NULL DEFAULT 'unknown'::text,
    packet_loss_source text NOT NULL DEFAULT 'unknown'::text, packet_loss_quality text NOT NULL DEFAULT 'unknown'::text,
    CONSTRAINT ck_wan_line_probe_sample_endpoint_side_m0362 CHECK ((endpoint_side = ANY (ARRAY['A'::text, 'Z'::text]))),
    CONSTRAINT ck_wan_line_probe_sample_executor_type_m0362 CHECK ((executor_type = ANY (ARRAY['platform'::text, 'device_native'::text, 'agent'::text]))),
    CONSTRAINT ck_wan_line_probe_sample_loss_quality_m0362 CHECK ((packet_loss_quality = ANY (ARRAY['measured'::text, 'unweighted_legacy'::text, 'invalid'::text, 'unknown'::text]))),
    CONSTRAINT ck_wan_line_probe_sample_packet_counts_m0362 CHECK ((((sent_count IS NULL) AND (received_count IS NULL)) OR ((sent_count IS NOT NULL) AND (received_count IS NOT NULL) AND (sent_count > 0) AND (received_count >= 0) AND (received_count <= sent_count)))),
    CONSTRAINT ck_wan_line_probe_sample_scope_m0362 CHECK ((probe_scope = ANY (ARRAY['access_segment'::text, 'end_to_end_service'::text, 'application'::text]))),
    CONSTRAINT wan_line_probe_samples_execution_status_check CHECK ((execution_status = ANY (ARRAY['completed'::text, 'failed'::text, 'skipped'::text, 'unsupported'::text, 'internal_error'::text]))),
    CONSTRAINT wan_line_probe_samples_path_status_check CHECK ((path_status = ANY (ARRAY['verified'::text, 'unverified'::text, 'invalid'::text, 'unsupported'::text]))),
    CONSTRAINT wan_line_probe_samples_pkey PRIMARY KEY (id),
    CONSTRAINT uq_wan_line_probe_sample_context_slot UNIQUE (context_id, scheduled_at)
);
CREATE TABLE IF NOT EXISTS wan_line_quality_slots (
    id text NOT NULL, tenant_id text NOT NULL, link_id text NOT NULL, slot_start timestamp with time zone NOT NULL,
    slot_end timestamp with time zone NOT NULL, configuration_version integer NOT NULL DEFAULT 1,
    policy_version integer NOT NULL DEFAULT 0, context_ids jsonb NOT NULL DEFAULT '[]'::jsonb,
    context_versions jsonb NOT NULL DEFAULT '[]'::jsonb, "status" text NOT NULL,
    reason_code text NOT NULL DEFAULT ''::text, reason text NOT NULL DEFAULT ''::text,
    evidence_refs jsonb NOT NULL DEFAULT '[]'::jsonb, sample_count integer NOT NULL DEFAULT 0,
    eligible_sample_count integer NOT NULL DEFAULT 0, sent_count integer NOT NULL DEFAULT 0,
    received_count integer NOT NULL DEFAULT 0, coverage_percent numeric,
    created_at timestamp with time zone NOT NULL DEFAULT clock_timestamp(),
    updated_at timestamp with time zone NOT NULL DEFAULT clock_timestamp(),
    algorithm_version text NOT NULL DEFAULT 'wan-sla-v1'::text,
    CONSTRAINT wan_line_quality_slots_status_check CHECK ((status = ANY (ARRAY['up'::text, 'down'::text, 'unknown'::text]))),
    CONSTRAINT wan_line_quality_slots_pkey PRIMARY KEY (id),
    CONSTRAINT uq_wan_line_quality_slot_version UNIQUE (link_id, slot_start, configuration_version, policy_version, algorithm_version)
);
CREATE TABLE IF NOT EXISTS wan_line_sla_snapshots (
    id text NOT NULL, tenant_id text NOT NULL, link_id text NOT NULL, window_key text NOT NULL,
    window_start timestamp with time zone NOT NULL, window_end timestamp with time zone NOT NULL,
    configuration_version integer NOT NULL DEFAULT 1, policy_version integer NOT NULL DEFAULT 0,
    algorithm_version text NOT NULL DEFAULT 'wan-sla-v1'::text, "status" text NOT NULL,
    reason_code text NOT NULL DEFAULT ''::text, reason text NOT NULL DEFAULT ''::text, observed_availability numeric,
    lower_bound numeric, upper_bound numeric, coverage_percent numeric, eligible_seconds bigint NOT NULL DEFAULT 0,
    up_seconds bigint NOT NULL DEFAULT 0, down_seconds bigint NOT NULL DEFAULT 0,
    unknown_seconds bigint NOT NULL DEFAULT 0, slot_count integer NOT NULL DEFAULT 0,
    up_slot_count integer NOT NULL DEFAULT 0, down_slot_count integer NOT NULL DEFAULT 0,
    unknown_slot_count integer NOT NULL DEFAULT 0, slot_stats jsonb NOT NULL DEFAULT '{}'::jsonb,
    evidence jsonb NOT NULL DEFAULT '{}'::jsonb, revision integer NOT NULL DEFAULT 1,
    created_at timestamp with time zone NOT NULL DEFAULT clock_timestamp(),
    updated_at timestamp with time zone NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT wan_line_sla_snapshots_pkey PRIMARY KEY (id),
    CONSTRAINT uq_wan_line_sla_snapshot_version UNIQUE (link_id, window_key, window_start, window_end, configuration_version, policy_version, algorithm_version)
);
CREATE TABLE IF NOT EXISTS wan_link_contract_history (
    id text NOT NULL, link_id text NOT NULL, tenant_id text NOT NULL, configuration_version integer NOT NULL,
    contracted_download_bps bigint NOT NULL, contracted_upload_bps bigint NOT NULL,
    provider text NOT NULL DEFAULT ''::text, circuit_number text NOT NULL DEFAULT ''::text,
    effective_at timestamp with time zone NOT NULL, changed_by text NOT NULL DEFAULT ''::text,
    snapshot jsonb NOT NULL DEFAULT '{}'::jsonb, CONSTRAINT wan_link_contract_history_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS wan_link_current_status (
    link_id text NOT NULL, sampled_at timestamp with time zone, download_bps bigint, upload_bps bigint,
    download_util_pct numeric(7,3), upload_util_pct numeric(7,3), admin_status text DEFAULT 'unknown'::text,
    oper_status text DEFAULT 'unknown'::text, collection_status text DEFAULT 'unknown'::text,
    health_status text NOT NULL DEFAULT 'unknown'::text, active_alert_count integer NOT NULL DEFAULT 0,
    last_success_at timestamp with time zone, consecutive_down_count integer NOT NULL DEFAULT 0,
    updated_at timestamp with time zone NOT NULL, z_admin_status text NOT NULL DEFAULT 'unknown'::text,
    z_oper_status text NOT NULL DEFAULT 'unknown'::text, transport_status text NOT NULL DEFAULT 'unknown'::text,
    application_status text NOT NULL DEFAULT 'unknown'::text,
    CONSTRAINT wan_link_current_status_pkey PRIMARY KEY (link_id)
);
CREATE TABLE IF NOT EXISTS wan_link_endpoint_history (
    id text NOT NULL, link_id text NOT NULL, tenant_id text NOT NULL, side text NOT NULL,
    endpoint_version integer NOT NULL, endpoint_type text NOT NULL, site_id text NOT NULL DEFAULT ''::text,
    device_id text, interface_id text, if_index integer, site_name text NOT NULL DEFAULT ''::text,
    endpoint_name text NOT NULL DEFAULT ''::text, counter_orientation text NOT NULL DEFAULT 'normal'::text,
    measurement_scope text NOT NULL DEFAULT 'shared_interface'::text, valid_from timestamp with time zone NOT NULL,
    valid_to timestamp with time zone, changed_by text NOT NULL DEFAULT ''::text,
    snapshot jsonb NOT NULL DEFAULT '{}'::jsonb, created_at timestamp with time zone NOT NULL DEFAULT clock_timestamp(),
    endpoint_role text NOT NULL DEFAULT 'unknown'::text, management_domain text NOT NULL DEFAULT 'unknown'::text,
    vrf_name text, peer_ip text, vlan_id integer, measurement_binding_version integer NOT NULL DEFAULT 1,
    CONSTRAINT ck_wan_endpoint_history_validity CHECK (((valid_to IS NULL) OR (valid_to >= valid_from))),
    CONSTRAINT ck_wan_link_endpoint_history_endpoint_role_m0360 CHECK ((endpoint_role = ANY (ARRAY['unknown'::text, 'ce'::text, 'pe'::text, 'internet_edge'::text, 'isp_gateway'::text, 'wan_edge'::text, 'dc_edge'::text, 'cloud_gateway'::text, 'handoff'::text]))),
    CONSTRAINT ck_wan_link_endpoint_history_management_domain_m0360 CHECK ((management_domain = ANY (ARRAY['unknown'::text, 'enterprise'::text, 'provider'::text, 'partner'::text]))),
    CONSTRAINT ck_wan_link_endpoint_history_measurement_binding_version_m0361 CHECK ((measurement_binding_version >= 1)),
    CONSTRAINT ck_wan_link_endpoint_history_vlan_id_m0360 CHECK (((vlan_id IS NULL) OR ((vlan_id >= 1) AND (vlan_id <= 4094)))),
    CONSTRAINT ck_wan_link_endpoint_history_vrf_name_length_m0360 CHECK (((vrf_name IS NULL) OR (char_length(vrf_name) <= 128))),
    CONSTRAINT wan_link_endpoint_history_endpoint_type_check CHECK ((endpoint_type = ANY (ARRAY['managed'::text, 'unmanaged'::text]))),
    CONSTRAINT wan_link_endpoint_history_side_check CHECK ((side = ANY (ARRAY['A'::text, 'Z'::text]))),
    CONSTRAINT wan_link_endpoint_history_pkey PRIMARY KEY (id),
    CONSTRAINT uq_wan_endpoint_history_version UNIQUE (link_id, side, endpoint_version)
);
CREATE TABLE IF NOT EXISTS wan_link_endpoints (
    id text NOT NULL, link_id text NOT NULL, side text NOT NULL, endpoint_type text NOT NULL, tenant_id text NOT NULL,
    site_id text NOT NULL DEFAULT ''::text, device_id text, interface_id text, if_index integer,
    site_name text NOT NULL DEFAULT ''::text, endpoint_name text NOT NULL DEFAULT ''::text,
    counter_orientation text NOT NULL DEFAULT 'normal'::text,
    measurement_scope text NOT NULL DEFAULT 'shared_interface'::text, created_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL, binding_version integer NOT NULL DEFAULT 1,
    endpoint_role text NOT NULL DEFAULT 'unknown'::text, management_domain text NOT NULL DEFAULT 'unknown'::text,
    vrf_name text, peer_ip text, vlan_id integer, measurement_binding_version integer NOT NULL DEFAULT 1,
    CONSTRAINT ck_wan_link_endpoint_managed_identity CHECK (((endpoint_type = 'unmanaged'::text) OR ((device_id IS NOT NULL) AND (interface_id IS NOT NULL) AND (if_index IS NOT NULL)))),
    CONSTRAINT ck_wan_link_endpoint_orientation CHECK ((counter_orientation = ANY (ARRAY['normal'::text, 'reversed'::text]))),
    CONSTRAINT ck_wan_link_endpoint_scope CHECK ((measurement_scope = ANY (ARRAY['dedicated'::text, 'shared_interface'::text]))),
    CONSTRAINT ck_wan_link_endpoint_side CHECK ((side = ANY (ARRAY['A'::text, 'Z'::text]))),
    CONSTRAINT ck_wan_link_endpoint_type CHECK ((endpoint_type = ANY (ARRAY['managed'::text, 'unmanaged'::text]))),
    CONSTRAINT ck_wan_link_endpoints_endpoint_role_m0360 CHECK ((endpoint_role = ANY (ARRAY['unknown'::text, 'ce'::text, 'pe'::text, 'internet_edge'::text, 'isp_gateway'::text, 'wan_edge'::text, 'dc_edge'::text, 'cloud_gateway'::text, 'handoff'::text]))),
    CONSTRAINT ck_wan_link_endpoints_management_domain_m0360 CHECK ((management_domain = ANY (ARRAY['unknown'::text, 'enterprise'::text, 'provider'::text, 'partner'::text]))),
    CONSTRAINT ck_wan_link_endpoints_measurement_binding_version_m0361 CHECK ((measurement_binding_version >= 1)),
    CONSTRAINT ck_wan_link_endpoints_vlan_id_m0360 CHECK (((vlan_id IS NULL) OR ((vlan_id >= 1) AND (vlan_id <= 4094)))),
    CONSTRAINT ck_wan_link_endpoints_vrf_name_length_m0360 CHECK (((vrf_name IS NULL) OR (char_length(vrf_name) <= 128))),
    CONSTRAINT wan_link_endpoints_pkey PRIMARY KEY (id), CONSTRAINT uq_wan_link_endpoint_side UNIQUE (link_id, side)
);
CREATE TABLE IF NOT EXISTS wan_link_group_members (
    group_id text NOT NULL, link_id text NOT NULL, role text NOT NULL DEFAULT 'primary'::text,
    priority integer NOT NULL DEFAULT 100, weight integer NOT NULL DEFAULT 1,
    created_at timestamp with time zone NOT NULL, updated_at timestamp with time zone NOT NULL,
    CONSTRAINT wan_link_group_members_pkey PRIMARY KEY (group_id, link_id)
);
CREATE TABLE IF NOT EXISTS wan_link_groups (
    id text NOT NULL, group_name text NOT NULL, "mode" text NOT NULL DEFAULT 'primary_backup'::text,
    site_id text DEFAULT ''::text, provider text DEFAULT ''::text, enabled boolean NOT NULL DEFAULT true,
    created_at timestamp with time zone NOT NULL, updated_at timestamp with time zone NOT NULL,
    CONSTRAINT wan_link_groups_pkey PRIMARY KEY (id), CONSTRAINT wan_link_groups_group_name_key UNIQUE (group_name)
);
CREATE TABLE IF NOT EXISTS wan_link_samples_1h (
    link_id text NOT NULL, bucket_start timestamp with time zone NOT NULL, sample_count integer NOT NULL DEFAULT 0,
    coverage_pct numeric(6,2), avg_download_bps bigint, avg_upload_bps bigint, max_download_bps bigint,
    max_upload_bps bigint, p95_download_bps bigint, p95_upload_bps bigint, avg_download_util_pct numeric(7,3),
    avg_upload_util_pct numeric(7,3), max_download_util_pct numeric(7,3), max_upload_util_pct numeric(7,3),
    in_error_total bigint, out_error_total bigint, in_discard_total bigint, out_discard_total bigint,
    quality_flags jsonb NOT NULL DEFAULT '{}'::jsonb, updated_at timestamp with time zone NOT NULL,
    p95_download_util_pct numeric(7,3), p95_upload_util_pct numeric(7,3), valid_sample_count bigint NOT NULL DEFAULT 0,
    high_70_minutes bigint NOT NULL DEFAULT 0, high_85_minutes bigint NOT NULL DEFAULT 0,
    high_95_minutes bigint NOT NULL DEFAULT 0, avg_in_error_rate numeric(20,6), avg_out_error_rate numeric(20,6),
    avg_in_discard_rate numeric(20,6), avg_out_discard_rate numeric(20,6),
    CONSTRAINT wan_link_samples_1h_pkey PRIMARY KEY (link_id, bucket_start)
);
CREATE TABLE IF NOT EXISTS wan_link_samples_1m (
    id text NOT NULL, link_id text NOT NULL, sampled_at timestamp with time zone NOT NULL, in_octets numeric(20,0),
    out_octets numeric(20,0), download_bps bigint, upload_bps bigint, download_util_pct numeric(7,3),
    upload_util_pct numeric(7,3), in_error_delta bigint, out_error_delta bigint, in_discard_delta bigint,
    out_discard_delta bigint, admin_status text DEFAULT 'unknown'::text, oper_status text DEFAULT 'unknown'::text,
    collection_status text NOT NULL DEFAULT 'success'::text, quality_flags jsonb NOT NULL DEFAULT '{}'::jsonb,
    collection_latency_ms integer, created_at timestamp with time zone NOT NULL, in_octets_hc numeric(20,0),
    out_octets_hc numeric(20,0), in_octets_32 bigint, out_octets_32 bigint, counter_width integer,
    counter_source text DEFAULT 'unknown'::text, counter_quality text DEFAULT 'unknown'::text, device_uptime_cs bigint,
    in_errors bigint, out_errors bigint, in_discards bigint, out_discards bigint, in_error_rate numeric(20,6),
    out_error_rate numeric(20,6), in_discard_rate numeric(20,6), out_discard_rate numeric(20,6),
    CONSTRAINT wan_link_samples_1m_pkey PRIMARY KEY (id),
    CONSTRAINT uq_wan_sample_link_time UNIQUE (link_id, sampled_at)
);
CREATE TABLE IF NOT EXISTS wan_link_samples_5m (
    link_id text NOT NULL, bucket_start timestamp with time zone NOT NULL, sample_count integer NOT NULL DEFAULT 0,
    coverage_pct numeric(6,2), avg_download_bps bigint, avg_upload_bps bigint, max_download_bps bigint,
    max_upload_bps bigint, p95_download_bps bigint, p95_upload_bps bigint, avg_download_util_pct numeric(7,3),
    avg_upload_util_pct numeric(7,3), max_download_util_pct numeric(7,3), max_upload_util_pct numeric(7,3),
    in_error_total bigint, out_error_total bigint, in_discard_total bigint, out_discard_total bigint,
    quality_flags jsonb NOT NULL DEFAULT '{}'::jsonb, updated_at timestamp with time zone NOT NULL,
    p95_download_util_pct numeric(7,3), p95_upload_util_pct numeric(7,3), valid_sample_count bigint NOT NULL DEFAULT 0,
    high_70_minutes bigint NOT NULL DEFAULT 0, high_85_minutes bigint NOT NULL DEFAULT 0,
    high_95_minutes bigint NOT NULL DEFAULT 0, avg_in_error_rate numeric(20,6), avg_out_error_rate numeric(20,6),
    avg_in_discard_rate numeric(20,6), avg_out_discard_rate numeric(20,6),
    CONSTRAINT wan_link_samples_5m_pkey PRIMARY KEY (link_id, bucket_start)
);
CREATE TABLE IF NOT EXISTS wan_link_samples_daily (
    link_id text NOT NULL, bucket_start timestamp with time zone NOT NULL, sample_count integer NOT NULL DEFAULT 0,
    coverage_pct numeric(6,2), avg_download_bps bigint, avg_upload_bps bigint, max_download_bps bigint,
    max_upload_bps bigint, p95_download_bps bigint, p95_upload_bps bigint, avg_download_util_pct numeric(7,3),
    avg_upload_util_pct numeric(7,3), max_download_util_pct numeric(7,3), max_upload_util_pct numeric(7,3),
    in_error_total bigint, out_error_total bigint, in_discard_total bigint, out_discard_total bigint,
    quality_flags jsonb NOT NULL DEFAULT '{}'::jsonb, updated_at timestamp with time zone NOT NULL,
    p95_download_util_pct numeric(7,3), p95_upload_util_pct numeric(7,3), valid_sample_count bigint NOT NULL DEFAULT 0,
    high_70_minutes bigint NOT NULL DEFAULT 0, high_85_minutes bigint NOT NULL DEFAULT 0,
    high_95_minutes bigint NOT NULL DEFAULT 0, avg_in_error_rate numeric(20,6), avg_out_error_rate numeric(20,6),
    avg_in_discard_rate numeric(20,6), avg_out_discard_rate numeric(20,6),
    CONSTRAINT wan_link_samples_daily_pkey PRIMARY KEY (link_id, bucket_start)
);
CREATE TABLE IF NOT EXISTS wan_link_sla_policies (
    link_id text NOT NULL, tenant_id text NOT NULL, policy_version integer NOT NULL DEFAULT 1,
    policy_json jsonb NOT NULL DEFAULT '{}'::jsonb, updated_by text NOT NULL DEFAULT ''::text,
    updated_at timestamp with time zone NOT NULL, CONSTRAINT wan_link_sla_policies_pkey PRIMARY KEY (link_id)
);
CREATE TABLE IF NOT EXISTS wan_link_sla_policy_history (
    id text NOT NULL, link_id text NOT NULL, tenant_id text NOT NULL, policy_version integer NOT NULL,
    policy_json jsonb NOT NULL DEFAULT '{}'::jsonb, changed_by text NOT NULL DEFAULT ''::text,
    created_at timestamp with time zone NOT NULL, CONSTRAINT wan_link_sla_policy_history_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS wan_links (
    id text NOT NULL, link_name text NOT NULL, site_id text DEFAULT ''::text, site_name text DEFAULT ''::text,
    device_id text NOT NULL, interface_id text NOT NULL, interface_name text NOT NULL, if_index integer NOT NULL,
    provider text DEFAULT ''::text, circuit_number text DEFAULT ''::text, public_ip text DEFAULT ''::text,
    link_type text NOT NULL DEFAULT 'Internet'::text, link_role text NOT NULL DEFAULT 'primary'::text,
    direction_mode text NOT NULL DEFAULT 'normal'::text, contracted_download_bps bigint NOT NULL,
    contracted_upload_bps bigint NOT NULL, collection_interval_sec integer NOT NULL DEFAULT 60,
    timezone text NOT NULL DEFAULT 'Asia/Shanghai'::text, enabled boolean NOT NULL DEFAULT true,
    maintenance_window text DEFAULT ''::text, notes text DEFAULT ''::text, created_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL, tenant_id text NOT NULL DEFAULT 'tenant-default'::text,
    configuration_version integer NOT NULL DEFAULT 1, service_type text NOT NULL DEFAULT 'unknown'::text,
    business_purpose text NOT NULL DEFAULT 'unknown'::text, overlay_type text NOT NULL DEFAULT 'unknown'::text,
    access_medium text NOT NULL DEFAULT 'unknown'::text,
    CONSTRAINT ck_wan_links_access_medium_m0360 CHECK ((access_medium = ANY (ARRAY['unknown'::text, 'fiber'::text, 'copper'::text, 'cellular'::text, 'microwave'::text, 'satellite'::text, 'other'::text]))),
    CONSTRAINT ck_wan_links_business_purpose_m0360 CHECK ((business_purpose = ANY (ARRAY['unknown'::text, 'internet_access'::text, 'branch_interconnect'::text, 'dc_interconnect'::text, 'cloud_interconnect'::text, 'other'::text]))),
    CONSTRAINT ck_wan_links_overlay_type_m0360 CHECK ((overlay_type = ANY (ARRAY['unknown'::text, 'none'::text, 'sdwan'::text, 'ipsec'::text, 'gre'::text, 'other'::text]))),
    CONSTRAINT ck_wan_links_service_type_m0360 CHECK ((service_type = ANY (ARRAY['unknown'::text, 'dia'::text, 'broadband'::text, 'mpls_l3vpn'::text, 'mpls_l2vpn'::text, 'ethernet_private'::text, 'cloud_private'::text, 'dark_fiber'::text, 'other'::text]))),
    CONSTRAINT wan_links_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS wan_maintenance_windows (
    id text NOT NULL, site_id text DEFAULT ''::text, link_id text DEFAULT ''::text, name text NOT NULL,
    starts_at timestamp with time zone NOT NULL, ends_at timestamp with time zone NOT NULL,
    timezone text NOT NULL DEFAULT 'Asia/Shanghai'::text, reason text DEFAULT ''::text,
    enabled boolean NOT NULL DEFAULT true, created_by text DEFAULT ''::text,
    created_at timestamp with time zone NOT NULL, updated_at timestamp with time zone NOT NULL,
    device_id text DEFAULT ''::text, link_group_id text DEFAULT ''::text, recurrence text DEFAULT 'once'::text,
    deleted_at timestamp with time zone, CONSTRAINT wan_maintenance_windows_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS wan_probe_binding_audit (
    id text NOT NULL, binding_id text NOT NULL, "action" text NOT NULL, actor_id text DEFAULT ''::text,
    actor_name text DEFAULT ''::text, before_json jsonb NOT NULL DEFAULT '{}'::jsonb,
    after_json jsonb NOT NULL DEFAULT '{}'::jsonb, created_at timestamp with time zone NOT NULL,
    CONSTRAINT wan_probe_binding_audit_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS wan_probe_bindings (
    id text NOT NULL, link_id text NOT NULL, target_id text NOT NULL, route_mode text NOT NULL DEFAULT 'default'::text,
    source_ip text DEFAULT ''::text, priority integer NOT NULL DEFAULT 100, enabled boolean NOT NULL DEFAULT true,
    created_by text DEFAULT ''::text, created_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL, route_evidence_json jsonb NOT NULL DEFAULT '{}'::jsonb,
    updated_by text DEFAULT ''::text, purpose text NOT NULL DEFAULT 'availability'::text,
    endpoint_id text NOT NULL DEFAULT ''::text, endpoint_version integer NOT NULL DEFAULT 1,
    measurement_binding_version integer NOT NULL DEFAULT 1, probe_scope text NOT NULL DEFAULT 'access_segment'::text,
    endpoint_side text NOT NULL DEFAULT 'A'::text, executor_type text NOT NULL DEFAULT 'platform'::text,
    executor_id text NOT NULL DEFAULT ''::text, source_interface_id text NOT NULL DEFAULT ''::text,
    vrf_name text NOT NULL DEFAULT ''::text, binding_configuration_version integer NOT NULL DEFAULT 1,
    evidence_updated_at timestamp with time zone,
    CONSTRAINT ck_wan_probe_bindings_configuration_version_m0362 CHECK ((binding_configuration_version >= 1)),
    CONSTRAINT ck_wan_probe_bindings_endpoint_side_m0362 CHECK ((endpoint_side = ANY (ARRAY['A'::text, 'Z'::text]))),
    CONSTRAINT ck_wan_probe_bindings_executor_type_m0362 CHECK ((executor_type = ANY (ARRAY['platform'::text, 'device_native'::text, 'agent'::text]))),
    CONSTRAINT ck_wan_probe_bindings_route_mode_m0362 CHECK ((route_mode = ANY (ARRAY['default'::text, 'source_ip'::text, 'source_interface'::text, 'vrf'::text]))),
    CONSTRAINT ck_wan_probe_bindings_scope_m0362 CHECK ((probe_scope = ANY (ARRAY['access_segment'::text, 'end_to_end_service'::text, 'application'::text]))),
    CONSTRAINT wan_probe_bindings_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS wan_report_runs (
    id text NOT NULL, report_type text NOT NULL, period_start timestamp with time zone NOT NULL,
    period_end timestamp with time zone NOT NULL, "status" text NOT NULL DEFAULT 'queued'::text,
    scope_json jsonb NOT NULL DEFAULT '{}'::jsonb, result_json jsonb NOT NULL DEFAULT '{}'::jsonb,
    generated_by text DEFAULT ''::text, created_at timestamp with time zone NOT NULL,
    completed_at timestamp with time zone, report_version text DEFAULT 'wan-report-v1'::text,
    data_cutoff_at timestamp with time zone, exported_at timestamp with time zone, exported_by text DEFAULT ''::text,
    CONSTRAINT wan_report_runs_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS wan_retention_policies (
    id text NOT NULL, raw_days integer NOT NULL DEFAULT 30, five_min_days integer NOT NULL DEFAULT 180,
    hourly_days integer NOT NULL DEFAULT 730, daily_days integer NOT NULL DEFAULT 3650,
    alert_days integer NOT NULL DEFAULT 1095, enabled boolean NOT NULL DEFAULT true,
    updated_at timestamp with time zone NOT NULL, CONSTRAINT wan_retention_policies_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS wan_retention_runs (
    id text NOT NULL, started_at timestamp with time zone NOT NULL, completed_at timestamp with time zone,
    "status" text NOT NULL, policy_json jsonb NOT NULL DEFAULT '{}'::jsonb,
    deleted_json jsonb NOT NULL DEFAULT '{}'::jsonb, error_message text DEFAULT ''::text,
    CONSTRAINT wan_retention_runs_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS wan_service_circuit_members (
    tenant_id text NOT NULL, service_id text NOT NULL, circuit_id text NOT NULL,
    membership_role text NOT NULL DEFAULT 'transport'::text, sort_order integer NOT NULL DEFAULT 0,
    added_at timestamp with time zone NOT NULL DEFAULT CURRENT_TIMESTAMP, added_by text NOT NULL DEFAULT ''::text,
    CONSTRAINT ck_wan_service_member_role_m0363 CHECK ((membership_role = ANY (ARRAY['transport'::text, 'access'::text, 'primary'::text, 'backup'::text, 'other'::text]))),
    CONSTRAINT ck_wan_service_member_sort_m0363 CHECK ((sort_order >= 0)),
    CONSTRAINT wan_service_circuit_members_pkey PRIMARY KEY (tenant_id, service_id, circuit_id)
);
CREATE TABLE IF NOT EXISTS wan_service_configuration_history (
    id text NOT NULL, tenant_id text NOT NULL, service_id text NOT NULL, configuration_version integer NOT NULL,
    changed_by text NOT NULL DEFAULT ''::text, changed_at timestamp with time zone NOT NULL DEFAULT CURRENT_TIMESTAMP,
    snapshot jsonb NOT NULL DEFAULT '{}'::jsonb,
    CONSTRAINT ck_wan_service_configuration_snapshot_m0363 CHECK ((jsonb_typeof(snapshot) = 'object'::text)),
    CONSTRAINT wan_service_configuration_history_pkey PRIMARY KEY (id),
    CONSTRAINT uq_wan_service_configuration_version_m0363 UNIQUE (tenant_id, service_id, configuration_version)
);
CREATE TABLE IF NOT EXISTS wan_service_endpoints (
    id text NOT NULL, tenant_id text NOT NULL, service_id text NOT NULL, endpoint_key text NOT NULL,
    endpoint_role text NOT NULL DEFAULT 'unknown'::text, endpoint_type text NOT NULL DEFAULT 'unmanaged'::text,
    site_id text NOT NULL, endpoint_name text NOT NULL DEFAULT ''::text, device_id text, interface_id text,
    if_index integer, created_at timestamp with time zone NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at timestamp with time zone NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT ck_wan_service_endpoint_identity_m0363 CHECK ((((device_id IS NULL) AND (interface_id IS NULL) AND (if_index IS NULL)) OR ((device_id IS NOT NULL) AND (interface_id IS NOT NULL) AND (if_index IS NOT NULL) AND (if_index > 0)))),
    CONSTRAINT ck_wan_service_endpoint_key_m0363 CHECK (((char_length(btrim(endpoint_key)) >= 1) AND (char_length(btrim(endpoint_key)) <= 128))),
    CONSTRAINT ck_wan_service_endpoint_managed_m0363 CHECK (((endpoint_type = 'unmanaged'::text) OR ((device_id IS NOT NULL) AND (interface_id IS NOT NULL) AND (if_index IS NOT NULL)))),
    CONSTRAINT ck_wan_service_endpoint_role_m0363 CHECK ((endpoint_role = ANY (ARRAY['unknown'::text, 'ce'::text, 'pe'::text, 'internet_edge'::text, 'isp_gateway'::text, 'wan_edge'::text, 'dc_edge'::text, 'cloud_gateway'::text, 'handoff'::text]))),
    CONSTRAINT ck_wan_service_endpoint_site_m0363 CHECK ((char_length(btrim(site_id)) > 0)),
    CONSTRAINT ck_wan_service_endpoint_type_m0363 CHECK ((endpoint_type = ANY (ARRAY['managed'::text, 'unmanaged'::text]))),
    CONSTRAINT wan_service_endpoints_pkey PRIMARY KEY (id),
    CONSTRAINT uq_wan_service_endpoint_key_m0363 UNIQUE (tenant_id, service_id, endpoint_key)
);
CREATE TABLE IF NOT EXISTS wan_service_path_evidence (
    id text NOT NULL, tenant_id text NOT NULL, service_id text NOT NULL, configuration_version integer NOT NULL,
    path_scope text NOT NULL, "status" text NOT NULL DEFAULT 'unknown'::text, reason text NOT NULL DEFAULT ''::text,
    sample_quality text NOT NULL DEFAULT 'unknown'::text, freshness_window_sec integer NOT NULL DEFAULT 300,
    "source" text NOT NULL DEFAULT ''::text, observed_at timestamp with time zone NOT NULL, latency_ms numeric,
    packet_loss_percent numeric, evidence_json jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at timestamp with time zone NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT ck_wan_service_evidence_configuration_version_m0363 CHECK ((configuration_version >= 1)),
    CONSTRAINT ck_wan_service_evidence_freshness_m0363 CHECK (((freshness_window_sec >= 1) AND (freshness_window_sec <= 86400))),
    CONSTRAINT ck_wan_service_evidence_json_m0363 CHECK ((jsonb_typeof(evidence_json) = 'object'::text)),
    CONSTRAINT ck_wan_service_evidence_latency_m0363 CHECK (((latency_ms IS NULL) OR (latency_ms >= (0)::numeric))),
    CONSTRAINT ck_wan_service_evidence_loss_m0363 CHECK (((packet_loss_percent IS NULL) OR ((packet_loss_percent >= (0)::numeric) AND (packet_loss_percent <= (100)::numeric)))),
    CONSTRAINT ck_wan_service_evidence_quality_m0363 CHECK ((sample_quality = ANY (ARRAY['valid'::text, 'invalid'::text, 'unknown'::text]))),
    CONSTRAINT ck_wan_service_evidence_scope_m0363 CHECK ((path_scope = ANY (ARRAY['ce_pe'::text, 'ce_ce'::text, 'end_to_end'::text]))),
    CONSTRAINT ck_wan_service_evidence_status_m0363 CHECK ((status = ANY (ARRAY['healthy'::text, 'degraded'::text, 'unhealthy'::text, 'unknown'::text]))),
    CONSTRAINT wan_service_path_evidence_pkey PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS wan_services (
    id text NOT NULL, tenant_id text NOT NULL, service_code text NOT NULL, name text NOT NULL,
    service_type text NOT NULL DEFAULT 'unknown'::text, description text NOT NULL DEFAULT ''::text,
    "status" text NOT NULL DEFAULT 'active'::text, configuration_version integer NOT NULL DEFAULT 1,
    created_at timestamp with time zone NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at timestamp with time zone NOT NULL DEFAULT CURRENT_TIMESTAMP, created_by text NOT NULL DEFAULT ''::text,
    updated_by text NOT NULL DEFAULT ''::text,
    CONSTRAINT ck_wan_services_code_m0363 CHECK ((char_length(btrim(service_code)) > 0)),
    CONSTRAINT ck_wan_services_configuration_version_m0363 CHECK ((configuration_version >= 1)),
    CONSTRAINT ck_wan_services_name_m0363 CHECK ((char_length(btrim(name)) > 0)),
    CONSTRAINT ck_wan_services_status_m0363 CHECK ((status = ANY (ARRAY['active'::text, 'inactive'::text, 'retired'::text]))),
    CONSTRAINT ck_wan_services_type_m0363 CHECK ((service_type = ANY (ARRAY['unknown'::text, 'l3vpn'::text, 'l2vpn'::text, 'sdwan_overlay'::text, 'ipsec_vpn'::text, 'cloud_private'::text, 'other'::text]))),
    CONSTRAINT wan_services_pkey PRIMARY KEY (id),
    CONSTRAINT uq_wan_services_tenant_code_m0363 UNIQUE (tenant_id, service_code),
    CONSTRAINT uq_wan_services_tenant_id_m0363 UNIQUE (tenant_id, id)
);

CREATE TABLE IF NOT EXISTS wan_link_samples_1m_partitioned (
    id text NOT NULL, link_id text NOT NULL, sampled_at timestamp with time zone NOT NULL,
    in_octets numeric(20,0), out_octets numeric(20,0), download_bps bigint, upload_bps bigint,
    download_util_pct numeric(7,3), upload_util_pct numeric(7,3), in_error_delta bigint, out_error_delta bigint,
    in_discard_delta bigint, out_discard_delta bigint, admin_status text, oper_status text,
    collection_status text NOT NULL, quality_flags jsonb NOT NULL DEFAULT '{}'::jsonb,
    collection_latency_ms integer, created_at timestamp with time zone NOT NULL,
    in_octets_hc numeric(20,0), out_octets_hc numeric(20,0), in_octets_32 bigint, out_octets_32 bigint,
    counter_width integer, counter_source text, counter_quality text, device_uptime_cs bigint,
    in_errors bigint, out_errors bigint, in_discards bigint, out_discards bigint,
    in_error_rate numeric(20,6), out_error_rate numeric(20,6),
    in_discard_rate numeric(20,6), out_discard_rate numeric(20,6),
    CONSTRAINT wan_link_samples_1m_partitioned_pkey PRIMARY KEY (link_id, sampled_at)
) PARTITION BY RANGE (sampled_at);
-- === 3. INDEXES (BASELINE) ===
CREATE INDEX IF NOT EXISTS ix_action_definitions_created_at ON action_definitions USING btree (created_at);
CREATE INDEX IF NOT EXISTS ix_ai_agent_code ON ai_agent USING btree (code);
CREATE INDEX IF NOT EXISTS ix_ai_agent_run_scope ON ai_agent_run USING btree (tenant_id, user_id_opaque, status, started_at);
CREATE INDEX IF NOT EXISTS ix_ai_agent_run_status ON ai_agent_run USING btree (status);
CREATE INDEX IF NOT EXISTS ix_ai_agent_step_runid ON ai_agent_step USING btree (run_id);
CREATE INDEX IF NOT EXISTS ix_ai_agent_step_scope ON ai_agent_step USING btree (tenant_id, user_id_opaque, run_id, step_no);
CREATE INDEX IF NOT EXISTS ix_ai_attachment_security_tenant ON ai_attachment_security_events USING btree (tenant_id, created_at);
CREATE INDEX IF NOT EXISTS ix_ai_feedback_conversation ON ai_conversation_feedback USING btree (tenant_id, conversation_id, created_at);
CREATE INDEX IF NOT EXISTS ix_ai_diagnostic_case_scope ON ai_diagnostic_cases USING btree (tenant_id, created_by_opaque, status, updated_at);
CREATE INDEX IF NOT EXISTS ix_ai_diagnostic_cases_tenant ON ai_diagnostic_cases USING btree (tenant_id, status, updated_at);
CREATE INDEX IF NOT EXISTS ix_ai_diagnostic_run_scope ON ai_diagnostic_runs USING btree (tenant_id, user_id_opaque, state, started_at);
CREATE INDEX IF NOT EXISTS ix_ai_diagnostic_step_scope ON ai_diagnostic_steps USING btree (tenant_id, user_id_opaque, run_id, step_no);
CREATE INDEX IF NOT EXISTS ix_ai_diagnostic_steps_run ON ai_diagnostic_steps USING btree (tenant_id, run_id, step_no);
CREATE INDEX IF NOT EXISTS ix_ai_doc_retrieval_version ON ai_document USING btree (tenant_id, status, retrieval_index_version);
CREATE INDEX IF NOT EXISTS ix_ai_document_acl_principals ON ai_document USING gin (acl_principals);
CREATE INDEX IF NOT EXISTS ix_ai_document_canonical_url ON ai_document USING btree (tenant_id, canonical_url);
CREATE INDEX IF NOT EXISTS ix_ai_document_category ON ai_document USING btree (document_category);
CREATE INDEX IF NOT EXISTS ix_ai_document_cli_platform ON ai_document USING btree (cli_platform);
CREATE INDEX IF NOT EXISTS ix_ai_document_content_hash ON ai_document USING btree (content_hash);
CREATE INDEX IF NOT EXISTS ix_ai_document_feature ON ai_document USING btree (feature);
CREATE INDEX IF NOT EXISTS ix_ai_document_metadata_gin ON ai_document USING gin (metadata_json);
CREATE INDEX IF NOT EXISTS ix_ai_document_source_content_hash ON ai_document USING btree (tenant_id, source_content_hash);
CREATE INDEX IF NOT EXISTS ix_ai_document_status ON ai_document USING btree (status);
CREATE INDEX IF NOT EXISTS ix_ai_document_train ON ai_document USING btree (software_train);
CREATE INDEX IF NOT EXISTS ix_ai_document_vendor ON ai_document USING btree (vendor);
CREATE INDEX IF NOT EXISTS ix_ai_documents_scope ON ai_document USING btree (tenant_id, status, vendor, platform);
CREATE UNIQUE INDEX IF NOT EXISTS ux_ai_document_document_id ON ai_document USING btree (document_id) WHERE (document_id IS NOT NULL);
CREATE INDEX IF NOT EXISTS ix_ai_chunk_embedding_vector_hnsw ON ai_document_chunk USING hnsw (embedding_vector vector_cosine_ops);
CREATE INDEX IF NOT EXISTS ix_ai_chunk_retrieval_version ON ai_document_chunk USING btree (document_id, retrieval_index_version);
CREATE INDEX IF NOT EXISTS ix_ai_chunk_search_fts ON ai_document_chunk USING gin (to_tsvector('simple'::regconfig, COALESCE(search_text, ''::text)));
CREATE INDEX IF NOT EXISTS ix_ai_chunk_search_trgm ON ai_document_chunk USING gin (search_text gin_trgm_ops);
CREATE INDEX IF NOT EXISTS ix_ai_doc_chunk_docid ON ai_document_chunk USING btree (document_id);
CREATE INDEX IF NOT EXISTS ix_ai_doc_chunk_neighbor_projection ON ai_document_chunk USING btree (document_id, ordinal, chunk_role);
CREATE INDEX IF NOT EXISTS ix_ai_doc_chunk_parent ON ai_document_chunk USING btree (document_id, parent_chunk_id, ordinal);
CREATE INDEX IF NOT EXISTS ix_ai_doc_chunk_type ON ai_document_chunk USING btree (document_id, chunk_role, chunk_type, is_retrieval_candidate);
CREATE INDEX IF NOT EXISTS ix_ai_document_chunk_document ON ai_document_chunk USING btree (document_id, chunk_index);
CREATE INDEX IF NOT EXISTS ix_ai_document_chunk_metadata_gin ON ai_document_chunk USING gin (metadata_json);
CREATE INDEX IF NOT EXISTS ix_ai_document_revision_document ON ai_document_revision USING btree (tenant_id, document_id, revision_no DESC);
CREATE INDEX IF NOT EXISTS ix_ai_document_revision_hash ON ai_document_revision USING btree (tenant_id, content_hash);
CREATE INDEX IF NOT EXISTS ix_ai_document_revision_observation ON ai_document_revision USING btree (tenant_id, document_id, record_type, checked_at DESC);
CREATE INDEX IF NOT EXISTS ix_ai_document_revision_source ON ai_document_revision USING btree (tenant_id, canonical_url, fetched_at DESC);
CREATE UNIQUE INDEX IF NOT EXISTS ux_ai_document_revision_content ON ai_document_revision USING btree (tenant_id, document_id, content_hash) WHERE ((content_hash <> ''::text) AND (record_type = 'document_revision'::text));
CREATE UNIQUE INDEX IF NOT EXISTS ux_ai_document_revision_source_observation ON ai_document_revision USING btree (tenant_id, source_observation_id) WHERE (source_observation_id <> ''::text);
CREATE INDEX IF NOT EXISTS ix_ai_evidence_scope ON ai_evidence USING btree (tenant_id, user_id_opaque, task_id, collected_at);
CREATE INDEX IF NOT EXISTS ix_ai_evidence_task ON ai_evidence USING btree (task_id, collected_at);
CREATE INDEX IF NOT EXISTS ix_ai_experiment_case_result_tenant_run ON ai_experiment_case_result USING btree (tenant_id, experiment_run_id, case_id);
CREATE INDEX IF NOT EXISTS ix_ai_experiment_run_tenant_status ON ai_experiment_run USING btree (tenant_id, status, created_at DESC);
CREATE INDEX IF NOT EXISTS ix_ai_knowledge_base_scope ON ai_knowledge_base USING btree (tenant_id, enabled);
CREATE INDEX IF NOT EXISTS ix_ai_knowledge_directory_tree ON ai_knowledge_directory USING btree (tenant_id, knowledge_base_id, parent_id, sort_order, name);
CREATE INDEX IF NOT EXISTS ix_ai_kb_doc_action_document ON ai_knowledge_document_action USING btree (tenant_id, document_id, created_at DESC);
CREATE INDEX IF NOT EXISTS ix_ai_kb_doc_action_tenant_created ON ai_knowledge_document_action USING btree (tenant_id, created_at DESC);
CREATE INDEX IF NOT EXISTS ix_ai_knowledge_reindex_job_operation ON ai_knowledge_reindex_job USING btree (tenant_id, operation, created_at);
CREATE INDEX IF NOT EXISTS ix_ai_knowledge_reindex_job_status ON ai_knowledge_reindex_job USING btree (tenant_id, status, created_at);
CREATE INDEX IF NOT EXISTS ix_ai_messages_actual_model ON ai_messages USING btree (actual_model_id, provider_id);
CREATE INDEX IF NOT EXISTS ix_ai_messages_conversation ON ai_messages USING btree (conversation_id, sequence_no);
CREATE INDEX IF NOT EXISTS ix_ai_messages_execution_mode ON ai_messages USING btree (conversation_id, execution_mode, created_at);
CREATE INDEX IF NOT EXISTS ix_ai_model_default ON ai_model USING btree (is_default);
CREATE INDEX IF NOT EXISTS ix_ai_model_health ON ai_model USING btree (health_status, enabled);
CREATE INDEX IF NOT EXISTS ix_ai_model_provider ON ai_model USING btree (provider_id);
CREATE UNIQUE INDEX IF NOT EXISTS ux_ai_model_provider_code ON ai_model USING btree (provider_id, model_code);
CREATE INDEX IF NOT EXISTS ix_ai_model_acl_lookup ON ai_model_acl USING btree (tenant_id, subject_type, subject_id, model_id);
CREATE INDEX IF NOT EXISTS ix_ai_model_health_check_model_time ON ai_model_health_check USING btree (model_id, checked_at);
CREATE INDEX IF NOT EXISTS ix_ai_model_health_check_time ON ai_model_health_check USING btree (checked_at);
CREATE INDEX IF NOT EXISTS ix_ai_model_route_priority ON ai_model_route USING btree (scene, priority, enabled);
CREATE INDEX IF NOT EXISTS ix_ai_model_route_scene ON ai_model_route USING btree (scene);
CREATE INDEX IF NOT EXISTS ix_ai_security_audits_tenant_created ON ai_outbound_audits USING btree (tenant_id, created_at);
CREATE INDEX IF NOT EXISTS ix_ai_prompt_code ON ai_prompt USING btree (code);
CREATE INDEX IF NOT EXISTS ix_ai_prompt_scene ON ai_prompt USING btree (scene);
CREATE INDEX IF NOT EXISTS ix_ai_prompt_version_lifecycle ON ai_prompt_version USING btree (prompt_id, change_type, version);
CREATE INDEX IF NOT EXISTS ix_ai_prompt_version_pid ON ai_prompt_version USING btree (prompt_id, version);
CREATE INDEX IF NOT EXISTS ix_ai_provider_enabled ON ai_provider USING btree (enabled);
CREATE INDEX IF NOT EXISTS ix_ai_provider_health ON ai_provider USING btree (health_status, enabled);
CREATE INDEX IF NOT EXISTS ix_ai_provider_type ON ai_provider USING btree (provider_type);
CREATE UNIQUE INDEX IF NOT EXISTS ux_ai_provider_name ON ai_provider USING btree (name);
CREATE INDEX IF NOT EXISTS ix_ai_provider_key_audit_provider ON ai_provider_key_audit USING btree (provider_id, created_at);
CREATE INDEX IF NOT EXISTS ix_ai_key_rotation_provider ON ai_provider_key_rotation USING btree (provider_id, status);
CREATE INDEX IF NOT EXISTS ix_ai_provider_security_controls ON ai_provider_security_controls USING btree (tenant_id, provider_id, kill_switch);
CREATE INDEX IF NOT EXISTS ix_ai_request_log_created ON ai_request_log USING btree (created_at);
CREATE INDEX IF NOT EXISTS ix_ai_request_log_reqid ON ai_request_log USING btree (request_id);
CREATE INDEX IF NOT EXISTS ix_ai_request_log_scene ON ai_request_log USING btree (scene);
CREATE INDEX IF NOT EXISTS ix_ai_retrieval_shadow_comparison_created_at ON ai_retrieval_shadow_comparison USING btree (created_at);
CREATE INDEX IF NOT EXISTS ix_ai_retrieval_shadow_comparison_query_hash ON ai_retrieval_shadow_comparison USING btree (query_hash);
CREATE INDEX IF NOT EXISTS ix_ai_runtime_rollout_tenant_mode ON ai_runtime_rollout USING btree (tenant_id, mode, updated_at DESC);
CREATE INDEX IF NOT EXISTS ix_ai_security_events_decision ON ai_security_events USING btree (tenant_id, decision, created_at);
CREATE INDEX IF NOT EXISTS ix_ai_security_events_request ON ai_security_events USING btree (request_id);
CREATE INDEX IF NOT EXISTS ix_ai_security_events_tenant_created ON ai_security_events USING btree (tenant_id, created_at);
CREATE INDEX IF NOT EXISTS ix_ai_security_incidents_status ON ai_security_incidents USING btree (status, created_at);
CREATE INDEX IF NOT EXISTS ix_ai_security_incidents_tenant_status_created ON ai_security_incidents USING btree (tenant_id, status, created_at);
CREATE INDEX IF NOT EXISTS ix_ai_security_scope_policy ON ai_security_scope_policies USING btree (tenant_id, scope_type, status);
CREATE INDEX IF NOT EXISTS ix_ai_shadow_observation_expiry ON ai_shadow_observation USING btree (expires_at);
CREATE INDEX IF NOT EXISTS ix_ai_shadow_observation_tenant_component ON ai_shadow_observation USING btree (tenant_id, component, observed_at DESC);
CREATE INDEX IF NOT EXISTS ix_ai_tasks_execution_scope ON ai_tasks USING btree (tenant_id, user_id_opaque, state, deadline_at, updated_at);
CREATE INDEX IF NOT EXISTS ix_ai_tasks_execution_token ON ai_tasks USING btree (execution_token, state, updated_at);
CREATE INDEX IF NOT EXISTS ix_ai_tasks_tenant_state ON ai_tasks USING btree (tenant_id, state, created_at);
CREATE INDEX IF NOT EXISTS ix_ai_tenant_security_controls ON ai_tenant_security_controls USING btree (tenant_id, kill_switch);
CREATE INDEX IF NOT EXISTS ix_ai_tool_name ON ai_tool USING btree (name);
CREATE INDEX IF NOT EXISTS ix_ai_tool_calls_scope ON ai_tool_calls USING btree (tenant_id, user_id_opaque, task_id, step_no);
CREATE INDEX IF NOT EXISTS ix_ai_tool_calls_task ON ai_tool_calls USING btree (task_id, step_no);
CREATE INDEX IF NOT EXISTS ix_ai_uat_case_signoff_events_case ON ai_uat_case_signoff_events USING btree (tenant_id, campaign_id, case_id, created_at);
CREATE INDEX IF NOT EXISTS ix_ai_uat_case_signoffs_tenant_campaign ON ai_uat_case_signoffs USING btree (tenant_id, campaign_id, status);
CREATE INDEX IF NOT EXISTS ix_ai_usage_date ON ai_usage_daily USING btree (date);
CREATE UNIQUE INDEX IF NOT EXISTS ux_ai_usage_daily_scope ON ai_usage_daily USING btree (date, provider_id, model_id, scene);
CREATE INDEX IF NOT EXISTS ix_ai_user_model_preference_model ON ai_user_model_preference USING btree (model_id, tenant_id);
CREATE INDEX IF NOT EXISTS idx_alarms_device ON alarms USING btree (device_id);
CREATE INDEX IF NOT EXISTS idx_alarms_status ON alarms USING btree (status);
CREATE INDEX IF NOT EXISTS ix_alert_activity_alert ON alert_activity USING btree (alert_id, created_at);
CREATE INDEX IF NOT EXISTS ix_alert_correlations_root ON alert_correlations USING btree (root_alert_id, confidence);
CREATE INDEX IF NOT EXISTS idx_alert_delivery_attempts_alert ON alert_delivery_attempts USING btree (alert_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_alert_delivery_attempts_delivery ON alert_delivery_attempts USING btree (delivery_id, attempt_no DESC);
CREATE INDEX IF NOT EXISTS idx_alert_delivery_attempts_status ON alert_delivery_attempts USING btree (status, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_alert_delivery_outbox_alert ON alert_delivery_outbox USING btree (alert_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_alert_delivery_outbox_claim ON alert_delivery_outbox USING btree (available_at, created_at, id) WHERE (status = ANY (ARRAY['pending'::text, 'processing'::text]));
CREATE INDEX IF NOT EXISTS idx_alert_delivery_outbox_expired_lease ON alert_delivery_outbox USING btree (lease_until, id) WHERE (status = 'processing'::text);
CREATE INDEX IF NOT EXISTS idx_alert_delivery_outbox_publish_ready ON alert_delivery_outbox USING btree (publish_available_at, available_at, created_at, id) WHERE (status = 'pending'::text);
CREATE INDEX IF NOT EXISTS idx_alert_delivery_outbox_status_created ON alert_delivery_outbox USING btree (status, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_alert_delivery_outbox_tenant ON alert_delivery_outbox USING btree (tenant_id, status, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_alert_events_created_at ON alert_events USING btree (created_at);
CREATE INDEX IF NOT EXISTS idx_alert_events_dedupe_key ON alert_events USING btree (dedupe_key);
CREATE INDEX IF NOT EXISTS idx_alert_events_device_id ON alert_events USING btree (device_id);
CREATE INDEX IF NOT EXISTS idx_alert_events_resolved_at ON alert_events USING btree (resolved_at);
CREATE INDEX IF NOT EXISTS idx_alert_mw_ends_at ON alert_maintenance_windows USING btree (ends_at);
CREATE INDEX IF NOT EXISTS idx_alert_mw_starts_at ON alert_maintenance_windows USING btree (starts_at);
CREATE INDEX IF NOT EXISTS idx_alert_mw_target_ip ON alert_maintenance_windows USING btree (target_ip);
CREATE INDEX IF NOT EXISTS idx_alert_rule_history_created_at ON alert_rule_history USING btree (created_at);
CREATE INDEX IF NOT EXISTS idx_alert_rule_history_rule_id ON alert_rule_history USING btree (rule_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_alert_rule_history_settings_id ON alert_rule_history USING btree (settings_id);
CREATE INDEX IF NOT EXISTS idx_alert_rule_history_tenant_created ON alert_rule_history USING btree (tenant_id, created_at DESC);
CREATE INDEX IF NOT EXISTS ix_alert_states_rule_target ON alert_rule_states USING btree (rule_id, target_key);
CREATE INDEX IF NOT EXISTS idx_alert_rules_enabled ON alert_rules USING btree (enabled);
CREATE INDEX IF NOT EXISTS idx_alert_rules_metric_type ON alert_rules USING btree (metric_type);
CREATE INDEX IF NOT EXISTS idx_alert_rules_tenant_metric ON alert_rules USING btree (tenant_id, metric_type, enabled);
CREATE INDEX IF NOT EXISTS ix_alert_storms_tenant_window ON alert_storms USING btree (tenant_id, window_start, status);
CREATE INDEX IF NOT EXISTS idx_arp_cache_expires ON arp_cache USING btree (expires_at);
CREATE INDEX IF NOT EXISTS idx_arp_cache_source_device ON arp_cache USING btree (source_device_id);
CREATE INDEX IF NOT EXISTS idx_arp_device_ip ON arp_table USING btree (device_id, ip_address);
CREATE INDEX IF NOT EXISTS idx_arp_mac ON arp_table USING btree (mac_address);
CREATE INDEX IF NOT EXISTS idx_asset_remote_desktop_profiles_asset_enabled ON asset_remote_desktop_profiles USING btree (asset_id, enabled, protocol);
CREATE INDEX IF NOT EXISTS idx_asset_ssh_profiles_asset_enabled ON asset_ssh_access_profiles USING btree (asset_id, enabled, port);
CREATE INDEX IF NOT EXISTS ix_asset_stack_members_asset ON asset_stack_members USING btree (asset_id, status, member_number);
CREATE UNIQUE INDEX IF NOT EXISTS uq_asset_stack_members_active_slot ON asset_stack_members USING btree (asset_id, member_number) WHERE (status = 'active'::text);
CREATE UNIQUE INDEX IF NOT EXISTS uq_asset_stack_members_active_sn ON asset_stack_members USING btree (tenant_id, lower(serial_number)) WHERE ((status = 'active'::text) AND (btrim(serial_number) <> ''::text));
CREATE UNIQUE INDEX IF NOT EXISTS uq_asset_stack_members_active_tag ON asset_stack_members USING btree (tenant_id, lower(physical_asset_tag)) WHERE ((status = 'active'::text) AND (btrim(physical_asset_tag) <> ''::text));
CREATE INDEX IF NOT EXISTS idx_asset_web_profiles_asset ON asset_web_access_profiles USING btree (asset_id, enabled);
CREATE UNIQUE INDEX IF NOT EXISTS uq_asset_web_access_endpoint ON asset_web_access_profiles USING btree (asset_id, scheme, lower(rtrim(target_host, '.'::text)), port, path);
CREATE INDEX IF NOT EXISTS idx_audit_events_actor_username ON audit_events USING btree (actor_username);
CREATE INDEX IF NOT EXISTS idx_audit_events_category ON audit_events USING btree (category);
CREATE INDEX IF NOT EXISTS idx_audit_events_created_at ON audit_events USING btree (created_at);
CREATE INDEX IF NOT EXISTS idx_audit_events_severity ON audit_events USING btree (severity);
CREATE INDEX IF NOT EXISTS idx_bgp_route_device ON bgp_route_table USING btree (device_id);
CREATE INDEX IF NOT EXISTS idx_bgp_route_prefix ON bgp_route_table USING btree (prefix);
CREATE INDEX IF NOT EXISTS idx_capacity_snap_device_date ON capacity_snapshots USING btree (device_id, snapshot_date);
CREATE INDEX IF NOT EXISTS idx_co_attachments_order ON change_order_control_sheet_attachments USING btree (order_id);
CREATE INDEX IF NOT EXISTS idx_change_orders_created_at ON change_orders USING btree (created_at);
CREATE INDEX IF NOT EXISTS idx_change_orders_incident_id ON change_orders USING btree (incident_id);
CREATE INDEX IF NOT EXISTS idx_change_orders_order_number ON change_orders USING btree (order_number);
CREATE INDEX IF NOT EXISTS idx_change_orders_requester ON change_orders USING btree (requester_username);
CREATE INDEX IF NOT EXISTS idx_change_orders_status ON change_orders USING btree (status);
CREATE INDEX IF NOT EXISTS ix_change_orders_tenant_status ON change_orders USING btree (tenant_id, status, created_at);
CREATE INDEX IF NOT EXISTS idx_cmdb_collection_snapshots_status ON cmdb_collection_snapshots USING btree (domain, attempt_status, last_attempt_at);
CREATE INDEX IF NOT EXISTS idx_cmdb_interface_addresses_device_ip ON cmdb_device_interface_address_observations USING btree (device_id, ip_address);
CREATE INDEX IF NOT EXISTS idx_cmdb_device_vlan_observations_site_vlan ON cmdb_device_vlan_observations USING btree (site_id, vlan_id, device_id);
CREATE INDEX IF NOT EXISTS idx_cmdb_vlan_port_observations_vlan_device ON cmdb_device_vlan_port_observations USING btree (vlan_id, device_id);
CREATE INDEX IF NOT EXISTS idx_cmdb_read_versions_updated_at ON cmdb_read_versions USING btree (updated_at);
CREATE INDEX IF NOT EXISTS idx_collector_sweep_completed ON collector_sweep_state USING btree (last_completed_at);
CREATE INDEX IF NOT EXISTS idx_collector_task_claim ON collector_task_queue USING btree (collector, status, available_at, priority);
CREATE INDEX IF NOT EXISTS idx_collector_task_lease ON collector_task_queue USING btree (collector, lease_until);
CREATE INDEX IF NOT EXISTS idx_collector_worker_slot_lease ON collector_worker_slots USING btree (collector, lease_until);
CREATE INDEX IF NOT EXISTS idx_compliance_findings_device_id ON compliance_findings USING btree (device_id);
CREATE INDEX IF NOT EXISTS idx_compliance_findings_last_seen_at ON compliance_findings USING btree (last_seen_at);
CREATE INDEX IF NOT EXISTS idx_compliance_findings_severity ON compliance_findings USING btree (severity);
CREATE INDEX IF NOT EXISTS idx_compliance_findings_status ON compliance_findings USING btree (status);
CREATE INDEX IF NOT EXISTS idx_compliance_runs_started_at ON compliance_runs USING btree (started_at);
CREATE INDEX IF NOT EXISTS ix_config_approval_mfa_steps_used_at ON config_approval_mfa_steps USING btree (used_at);
CREATE INDEX IF NOT EXISTS ix_config_approval_requests_expiry ON config_approval_requests USING btree (status, expires_at);
CREATE INDEX IF NOT EXISTS ix_config_approval_requests_requester ON config_approval_requests USING btree (requester_id, created_at);
CREATE INDEX IF NOT EXISTS idx_config_backup_policies_enabled_priority ON config_backup_policies USING btree (enabled, priority, name);
CREATE INDEX IF NOT EXISTS idx_config_backup_run_devices_device_id ON config_backup_run_devices USING btree (device_id, started_at DESC);
CREATE INDEX IF NOT EXISTS idx_config_backup_run_devices_run_id ON config_backup_run_devices USING btree (run_id, status);
CREATE INDEX IF NOT EXISTS idx_config_backup_runs_policy_started ON config_backup_runs USING btree (policy_id, started_at DESC);
CREATE INDEX IF NOT EXISTS idx_config_backup_runs_started_at ON config_backup_runs USING btree (started_at DESC);
CREATE INDEX IF NOT EXISTS idx_cfg_backup_device ON config_backups USING btree (device_id);
CREATE INDEX IF NOT EXISTS idx_cfg_backup_time ON config_backups USING btree (backup_time);
CREATE INDEX IF NOT EXISTS idx_config_baselines_snapshot ON config_baselines USING btree (snapshot_id);
CREATE INDEX IF NOT EXISTS idx_change_validation_device ON config_change_validation_workflows USING btree (device_id, created_at);
CREATE INDEX IF NOT EXISTS idx_config_compliance_scan_device ON config_compliance_scan_results USING btree (device_id, created_at);
CREATE INDEX IF NOT EXISTS idx_config_diff_cache_pair ON config_diff_cache USING btree (device_id, snapshot_a_id, snapshot_b_id);
CREATE INDEX IF NOT EXISTS idx_config_diff_confirmations_pair ON config_diff_confirmations USING btree (device_id, snapshot_a_id, snapshot_b_id);
CREATE INDEX IF NOT EXISTS idx_diff_reports_device ON config_diff_reports USING btree (device_id, generated_at);
CREATE INDEX IF NOT EXISTS idx_config_diff_source_links_pair ON config_diff_source_links USING btree (device_id, snapshot_a_id, snapshot_b_id);
CREATE INDEX IF NOT EXISTS idx_config_drift_checked ON config_drift_results USING btree (checked_at);
CREATE INDEX IF NOT EXISTS idx_config_drift_device ON config_drift_results USING btree (device_id);
CREATE INDEX IF NOT EXISTS idx_golden_baselines_enabled ON config_golden_baselines USING btree (enabled, updated_at);
CREATE INDEX IF NOT EXISTS idx_config_search_audit_actor_time ON config_search_audit USING btree (actor_username, created_at);
CREATE INDEX IF NOT EXISTS idx_config_search_documents_device ON config_search_documents USING btree (device_id, indexed_at);
CREATE INDEX IF NOT EXISTS idx_search_index_jobs_status ON config_search_index_jobs USING btree (status, created_at);
CREATE INDEX IF NOT EXISTS idx_config_search_objects_device ON config_search_objects USING btree (device_id, object_type, object_key);
CREATE INDEX IF NOT EXISTS idx_config_search_objects_snapshot ON config_search_objects USING btree (snapshot_id, object_type);
CREATE INDEX IF NOT EXISTS idx_search_object_history ON config_search_objects USING btree (object_type, object_key, first_seen_at, last_seen_at);
CREATE INDEX IF NOT EXISTS idx_config_snapshots_dev_type_ts ON config_snapshots USING btree (device_id, config_type, "timestamp" DESC);
CREATE INDEX IF NOT EXISTS idx_config_snapshots_device_ts ON config_snapshots USING btree (device_id, "timestamp" DESC);
CREATE INDEX IF NOT EXISTS idx_config_snapshots_policy_device_time ON config_snapshots USING btree (policy_id, device_id, "timestamp" DESC);
CREATE INDEX IF NOT EXISTS idx_config_snapshots_storage_config ON config_snapshots USING btree (storage_config_id);
CREATE INDEX IF NOT EXISTS idx_config_snapshots_storage_status ON config_snapshots USING btree (storage_status, storage_updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_config_snapshots_timestamp ON config_snapshots USING btree ("timestamp" DESC);
CREATE INDEX IF NOT EXISTS idx_template_profiles_template ON config_template_parameter_profiles USING btree (template_id, updated_at);
CREATE INDEX IF NOT EXISTS idx_template_render_history_template ON config_template_render_history USING btree (template_id, created_at);
CREATE INDEX IF NOT EXISTS idx_template_reviews_template ON config_template_reviews USING btree (template_id, reviewed_at);
CREATE INDEX IF NOT EXISTS idx_template_task_drafts_creator ON config_template_task_drafts USING btree (created_by, created_at);
CREATE INDEX IF NOT EXISTS idx_template_tests_template ON config_template_tests USING btree (template_id, template_version);
CREATE INDEX IF NOT EXISTS idx_template_versions_template ON config_template_versions USING btree (template_id, created_at);
CREATE INDEX IF NOT EXISTS idx_credential_sync_jobs_credential ON credential_password_sync_jobs USING btree (credential_id, status);
CREATE INDEX IF NOT EXISTS idx_credential_sync_targets_job ON credential_password_sync_targets USING btree (job_id, device_id);
CREATE INDEX IF NOT EXISTS ix_custom_scenarios_tenant ON custom_scenarios USING btree (tenant_id, updated_at);
CREATE INDEX IF NOT EXISTS idx_collection_status_collector_status ON device_collection_status USING btree (collector, status);
CREATE INDEX IF NOT EXISTS idx_collection_status_last_success ON device_collection_status USING btree (last_success_at);
CREATE INDEX IF NOT EXISTS idx_collection_status_retry ON device_collection_status USING btree (collector, circuit_state, next_retry_at);
CREATE INDEX IF NOT EXISTS idx_device_health_samples_device_ts ON device_health_samples USING btree (device_id, ts);
CREATE INDEX IF NOT EXISTS idx_device_health_samples_ts ON device_health_samples USING btree (ts);
CREATE INDEX IF NOT EXISTS idx_device_telemetry_hourly_device_id ON device_telemetry_hourly USING btree (device_id);
CREATE INDEX IF NOT EXISTS idx_device_telemetry_hourly_ts ON device_telemetry_hourly USING btree (ts_hour);
CREATE INDEX IF NOT EXISTS idx_device_telemetry_samples_dev_ts ON device_telemetry_samples USING btree (device_id, ts);
CREATE INDEX IF NOT EXISTS idx_device_telemetry_samples_ts ON device_telemetry_samples USING btree (ts);
CREATE UNIQUE INDEX IF NOT EXISTS idx_device_types_model_vendor ON device_types USING btree (model, vendor);
CREATE INDEX IF NOT EXISTS idx_devices_asset_id ON devices USING btree (asset_id);
CREATE INDEX IF NOT EXISTS idx_devices_credential ON devices USING btree (credential_id);
CREATE INDEX IF NOT EXISTS idx_devices_device_group_id ON devices USING btree (device_group_id);
CREATE INDEX IF NOT EXISTS idx_devices_ha_cluster ON devices USING btree (ha_cluster_id);
CREATE INDEX IF NOT EXISTS idx_devices_ip_address ON devices USING btree (ip_address);
CREATE INDEX IF NOT EXISTS idx_devices_site ON devices USING btree (site);
CREATE INDEX IF NOT EXISTS idx_devices_snmp_metric_profile_id ON devices USING btree (snmp_metric_profile_id);
CREATE INDEX IF NOT EXISTS idx_devices_status ON devices USING btree (status);
CREATE INDEX IF NOT EXISTS ix_devices_platform_profile ON devices USING btree (platform_profile_id);
CREATE INDEX IF NOT EXISTS ix_devices_site_binding ON devices USING btree (site_id, device_group_id);
CREATE INDEX IF NOT EXISTS ix_devices_tenant_id ON devices USING btree (tenant_id);
CREATE UNIQUE INDEX IF NOT EXISTS uq_devices_asset_id ON devices USING btree (asset_id) WHERE ((asset_id IS NOT NULL) AND (asset_id <> ''::text));
CREATE UNIQUE INDEX IF NOT EXISTS uq_devices_tenant_id_m0363 ON devices USING btree (tenant_id, id);
CREATE INDEX IF NOT EXISTS idx_disc_status ON discovery_jobs USING btree (status);
CREATE INDEX IF NOT EXISTS idx_discovery_observations_key ON discovery_observations USING btree (observed_type, observed_key);
CREATE INDEX IF NOT EXISTS idx_discovery_observations_run ON discovery_observations USING btree (run_id);
CREATE INDEX IF NOT EXISTS idx_discovery_runs_status ON discovery_runs USING btree (status);
CREATE INDEX IF NOT EXISTS idx_endpoint_history_ip ON endpoint_history USING btree (ip);
CREATE INDEX IF NOT EXISTS idx_endpoint_history_mac ON endpoint_history USING btree (mac);
CREATE INDEX IF NOT EXISTS idx_events_type_time ON events USING btree (event_type, event_time);
CREATE INDEX IF NOT EXISTS idx_edr_exec_status ON execution_device_results USING btree (execution_id, status);
CREATE INDEX IF NOT EXISTS idx_edr_execution_id ON execution_device_results USING btree (execution_id);
CREATE INDEX IF NOT EXISTS ix_execution_device_results_output_expiry ON execution_device_results USING btree (raw_output_expires_at);
CREATE INDEX IF NOT EXISTS idx_fiber_cables_locations ON fiber_cables USING btree (a_location_id, z_location_id);
CREATE INDEX IF NOT EXISTS idx_fiber_cables_site ON fiber_cables USING btree (site_id);
CREATE INDEX IF NOT EXISTS idx_fiber_cables_tenant_site ON fiber_cables USING btree (tenant_id, site_id);
CREATE INDEX IF NOT EXISTS idx_fiber_circuits_endpoints ON fiber_circuits USING btree (endpoint_a_id, endpoint_z_id);
CREATE INDEX IF NOT EXISTS idx_fiber_circuits_site ON fiber_circuits USING btree (site_id);
CREATE INDEX IF NOT EXISTS idx_fiber_connections_dst ON fiber_connections USING btree (dst_endpoint_id);
CREATE INDEX IF NOT EXISTS idx_fiber_connections_site ON fiber_connections USING btree (site_id);
CREATE INDEX IF NOT EXISTS idx_fiber_connections_src ON fiber_connections USING btree (src_endpoint_id);
CREATE INDEX IF NOT EXISTS idx_fiber_cores_cable_status ON fiber_cores USING btree (cable_id, status);
CREATE INDEX IF NOT EXISTS idx_fiber_enclosures_location ON fiber_enclosures USING btree (location_id);
CREATE INDEX IF NOT EXISTS idx_fiber_enclosures_rack ON fiber_enclosures USING btree (rack_id);
CREATE INDEX IF NOT EXISTS idx_fiber_enclosures_site ON fiber_enclosures USING btree (site_id);
CREATE INDEX IF NOT EXISTS idx_fiber_endpoints_core ON fiber_endpoints USING btree (core_id, end_side);
CREATE INDEX IF NOT EXISTS idx_fiber_endpoints_enclosure ON fiber_endpoints USING btree (enclosure_id, enclosure_port_no);
CREATE INDEX IF NOT EXISTS idx_fiber_endpoints_iface ON fiber_endpoints USING btree (interface_id, channel);
CREATE INDEX IF NOT EXISTS idx_fiber_endpoints_odf ON fiber_endpoints USING btree (odf_frame_id, odf_port_no);
CREATE INDEX IF NOT EXISTS idx_fiber_endpoints_site_kind ON fiber_endpoints USING btree (site_id, endpoint_kind);
CREATE UNIQUE INDEX IF NOT EXISTS uq_fiber_endpoints_core_end ON fiber_endpoints USING btree (core_id, end_side) WHERE ((endpoint_kind = 'core_end'::text) AND (core_id IS NOT NULL) AND (end_side = ANY (ARRAY['A'::text, 'Z'::text])));
CREATE UNIQUE INDEX IF NOT EXISTS uq_fiber_endpoints_enclosure_port ON fiber_endpoints USING btree (enclosure_id, enclosure_port_no, port_face, channel) WHERE ((endpoint_kind = 'enclosure_port'::text) AND (enclosure_id IS NOT NULL) AND (enclosure_port_no IS NOT NULL));
CREATE UNIQUE INDEX IF NOT EXISTS uq_fiber_endpoints_iface_channel ON fiber_endpoints USING btree (interface_id, channel) WHERE ((endpoint_kind = 'interface_channel'::text) AND (interface_id IS NOT NULL) AND (TRIM(BOTH FROM interface_id) <> ''::text));
CREATE UNIQUE INDEX IF NOT EXISTS uq_fiber_endpoints_odf_port ON fiber_endpoints USING btree (odf_frame_id, odf_port_no, port_face, channel) WHERE ((endpoint_kind = 'odf_port'::text) AND (odf_frame_id IS NOT NULL) AND (TRIM(BOTH FROM odf_frame_id) <> ''::text) AND (odf_port_no IS NOT NULL));
CREATE INDEX IF NOT EXISTS idx_fiber_measurements_target ON fiber_measurements USING btree (target_type, target_id, measured_at);
CREATE INDEX IF NOT EXISTS idx_fiber_route_segments_cable ON fiber_route_segments USING btree (cable_id, seq_no);
CREATE INDEX IF NOT EXISTS idx_fiber_route_segments_duct ON fiber_route_segments USING btree (shared_duct_code);
CREATE INDEX IF NOT EXISTS idx_fiber_route_segments_location ON fiber_route_segments USING btree (location_id);
CREATE INDEX IF NOT EXISTS idx_host_resource_samples_ts ON host_resource_samples USING btree (ts);
CREATE INDEX IF NOT EXISTS ix_incident_ticket_events_ticket ON incident_ticket_events USING btree (ticket_id, created_at, id);
CREATE INDEX IF NOT EXISTS ix_incident_ticket_links_change_order ON incident_ticket_links USING btree (change_order_id);
CREATE INDEX IF NOT EXISTS ix_incident_tickets_assignee ON incident_tickets USING btree (assignee_id, status, updated_at DESC);
CREATE INDEX IF NOT EXISTS ix_incident_tickets_group ON incident_tickets USING btree (assigned_group_id, status, updated_at DESC);
CREATE INDEX IF NOT EXISTS ix_incident_tickets_queue ON incident_tickets USING btree (status, updated_at DESC);
CREATE INDEX IF NOT EXISTS ix_incident_tickets_tenant ON incident_tickets USING btree (tenant_id, status, updated_at DESC);
CREATE UNIQUE INDEX IF NOT EXISTS uq_incident_tickets_ticket_number ON incident_tickets USING btree (ticket_number);
CREATE INDEX IF NOT EXISTS idx_correlation_rules_enabled ON inspection_correlation_rules USING btree (enabled);
CREATE INDEX IF NOT EXISTS idx_inspection_items_cat ON inspection_items USING btree (category);
CREATE INDEX IF NOT EXISTS idx_inspection_results_device_id ON inspection_results USING btree (device_id);
CREATE INDEX IF NOT EXISTS idx_inspection_results_health_status ON inspection_results USING btree (health_status);
CREATE INDEX IF NOT EXISTS idx_inspection_results_run_id ON inspection_results USING btree (run_id);
CREATE INDEX IF NOT EXISTS idx_inspection_runs_schedule_id ON inspection_runs USING btree (schedule_id);
CREATE INDEX IF NOT EXISTS idx_inspection_runs_started_at ON inspection_runs USING btree (started_at);
CREATE INDEX IF NOT EXISTS idx_inspection_runs_status ON inspection_runs USING btree (status);
CREATE INDEX IF NOT EXISTS idx_inspection_schedules_enabled ON inspection_schedules USING btree (enabled);
CREATE INDEX IF NOT EXISTS idx_interface_telemetry_1m_ts ON interface_telemetry_1m USING btree (ts_minute);
CREATE INDEX IF NOT EXISTS idx_interface_telemetry_raw_dev_intf_ts ON interface_telemetry_raw USING btree (device_id, interface_name, ts);
CREATE INDEX IF NOT EXISTS idx_interface_telemetry_raw_ts ON interface_telemetry_raw USING btree (ts);
CREATE INDEX IF NOT EXISTS idx_interfaces_device_id ON interfaces USING btree (device_id);
CREATE UNIQUE INDEX IF NOT EXISTS idx_interfaces_device_name ON interfaces USING btree (device_id, interface_name);
CREATE INDEX IF NOT EXISTS idx_interfaces_mac ON interfaces USING btree (mac_address);
CREATE UNIQUE INDEX IF NOT EXISTS idx_ip_addr_unique ON ip_addresses USING btree (subnet_id, address);
CREATE INDEX IF NOT EXISTS idx_ip_addresses_address_space ON ip_addresses USING btree (address_space_id, address_inet);
CREATE INDEX IF NOT EXISTS idx_ip_addresses_device_id ON ip_addresses USING btree (device_id);
CREATE INDEX IF NOT EXISTS idx_ip_addresses_inet ON ip_addresses USING btree (tenant_id, vrf_id, address_inet);
CREATE INDEX IF NOT EXISTS idx_ip_addresses_interface_id ON ip_addresses USING btree (interface_id);
CREATE INDEX IF NOT EXISTS idx_ip_addresses_subnet_status_address ON ip_addresses USING btree (subnet_id, status, address);
CREATE UNIQUE INDEX IF NOT EXISTS uq_ip_addresses_legacy_scope_active ON ip_addresses USING btree (COALESCE(tenant_id, 'tenant-default'::text), COALESCE(vrf_id, ''::text), address_inet) WHERE ((address_space_id IS NULL) AND (address_inet IS NOT NULL) AND (COALESCE(status, 'active'::text) <> ALL (ARRAY['released'::text, 'available'::text])));
CREATE UNIQUE INDEX IF NOT EXISTS uq_ip_addresses_space_active ON ip_addresses USING btree (address_space_id, address_inet) WHERE ((address_space_id IS NOT NULL) AND (address_inet IS NOT NULL) AND (COALESCE(status, 'active'::text) <> ALL (ARRAY['released'::text, 'available'::text])));
CREATE INDEX IF NOT EXISTS idx_ip_inventory_device_id ON ip_inventory USING btree (device_id);
CREATE INDEX IF NOT EXISTS idx_ip_inventory_device_vrf ON ip_inventory USING btree (device_id, vrf_name);
CREATE INDEX IF NOT EXISTS idx_ip_inventory_ip ON ip_inventory USING btree (ip);
CREATE UNIQUE INDEX IF NOT EXISTS idx_ip_subnets_network ON ip_subnets USING btree (network, prefix_len);
CREATE UNIQUE INDEX IF NOT EXISTS uq_ipam_address_spaces_tenant_name ON ipam_address_spaces USING btree (security_tenant_id, lower(btrim(name)));
CREATE UNIQUE INDEX IF NOT EXISTS uq_ipam_address_spaces_vrf ON ipam_address_spaces USING btree (vrf_id) WHERE (vrf_id IS NOT NULL);
CREATE UNIQUE INDEX IF NOT EXISTS uq_ipam_aggregates_tenant_cidr ON ipam_aggregates USING btree (tenant_id, prefix_cidr);
CREATE UNIQUE INDEX IF NOT EXISTS uq_ipam_asns_tenant_asn ON ipam_asns USING btree (tenant_id, asn);
CREATE INDEX IF NOT EXISTS idx_ipam_current_endpoint_observations_ip ON ipam_current_endpoint_observations USING btree (ip_address);
CREATE INDEX IF NOT EXISTS idx_ipam_current_fdb_observations_mac_vlan ON ipam_current_fdb_observations USING btree (mac_address, vlan_key);
CREATE INDEX IF NOT EXISTS idx_ipam_current_fhrp_observations_vip ON ipam_current_fhrp_observations USING btree (virtual_ip_key) WHERE (virtual_ip_key <> ''::text);
CREATE INDEX IF NOT EXISTS idx_ipam_device_routing_contexts_space_status ON ipam_device_routing_contexts USING btree (address_space_id, status, device_id);
CREATE INDEX IF NOT EXISTS idx_ipam_dhcp_mac ON ipam_dhcp_leases USING btree (mac_address);
CREATE INDEX IF NOT EXISTS idx_ipam_dhcp_tenant_address ON ipam_dhcp_leases USING btree (tenant_id, address);
CREATE INDEX IF NOT EXISTS idx_ipam_leases_pool_state ON ipam_dhcp_leases USING btree (pool_id, lease_state);
CREATE INDEX IF NOT EXISTS idx_ipam_leases_scope_pool_state ON ipam_dhcp_leases USING btree (address_space_id, pool_id, lease_state);
CREATE INDEX IF NOT EXISTS idx_ipam_leases_space_state ON ipam_dhcp_leases USING btree (address_space_id, lease_state);
CREATE UNIQUE INDEX IF NOT EXISTS uq_ipam_dhcp_external_identity ON ipam_dhcp_leases USING btree (COALESCE(tenant_id, 'tenant-default'::text), lower(btrim(COALESCE(dhcp_server, ''::text))), btrim(external_id)) WHERE ((external_id IS NOT NULL) AND (btrim(external_id) <> ''::text));
CREATE INDEX IF NOT EXISTS ix_ipam_discovery_observations_scope_ip ON ipam_discovery_observations USING btree (tenant_id, site_id, vrf_id, ip, source_observed_at DESC);
CREATE INDEX IF NOT EXISTS ix_ipam_discovery_observations_source ON ipam_discovery_observations USING btree (source_device_id, source_type, source_observed_at DESC);
CREATE INDEX IF NOT EXISTS ix_ipam_discovery_observations_source_identity ON ipam_discovery_observations USING btree (source_identity_key, source_observed_at DESC);
CREATE INDEX IF NOT EXISTS ix_ipam_discovery_scope_assertions_latest ON ipam_discovery_scope_assertions USING btree (source_identity_key, asserted_at DESC);
CREATE INDEX IF NOT EXISTS ix_ipam_discovery_snapshots_coverage ON ipam_discovery_snapshots USING btree (coverage_complete, tenant_id, site_id, vrf_id, observed_at);
CREATE INDEX IF NOT EXISTS ix_ipam_discovery_snapshots_device_time ON ipam_discovery_snapshots USING btree (device_id, projected_at DESC);
CREATE INDEX IF NOT EXISTS idx_ipam_fhrp_group_members_device ON ipam_fhrp_group_members USING btree (device_id, normalized_interface_name);
CREATE INDEX IF NOT EXISTS idx_ipam_fhrp_group_members_group ON ipam_fhrp_group_members USING btree (group_id, status);
CREATE INDEX IF NOT EXISTS idx_ipam_fhrp_group_vips_group ON ipam_fhrp_group_vips USING btree (group_id, vip_id);
CREATE INDEX IF NOT EXISTS idx_ipam_fhrp_groups_space_status ON ipam_fhrp_groups USING btree (address_space_id, status, protocol);
CREATE INDEX IF NOT EXISTS idx_ipam_pools_prefix ON ipam_pools USING btree (prefix_id);
CREATE INDEX IF NOT EXISTS idx_ipam_pools_space_status ON ipam_pools USING btree (address_space_id, status);
CREATE UNIQUE INDEX IF NOT EXISTS uq_ipam_rirs_tenant_name ON ipam_rirs USING btree (tenant_id, lower(name));
CREATE UNIQUE INDEX IF NOT EXISTS uq_ipam_route_targets_tenant_name ON ipam_route_targets USING btree (tenant_id, lower(name));
CREATE INDEX IF NOT EXISTS idx_ipam_vips_device ON ipam_vips USING btree (device_id);
CREATE INDEX IF NOT EXISTS idx_ipam_vips_space ON ipam_vips USING btree (address_space_id, status);
CREATE INDEX IF NOT EXISTS idx_ipam_vips_space_status ON ipam_vips USING btree (address_space_id, status);
CREATE UNIQUE INDEX IF NOT EXISTS uq_ipam_vips_space_host_active ON ipam_vips USING btree (address_space_id, address_inet) WHERE ((address_space_id IS NOT NULL) AND (address_inet IS NOT NULL) AND (COALESCE(status, 'active'::text) <> ALL (ARRAY['released'::text, 'deprecated'::text, 'disabled'::text])));
CREATE UNIQUE INDEX IF NOT EXISTS uq_ipam_vlan_groups_tenant_name ON ipam_vlan_groups USING btree (tenant_id, lower(name));
CREATE INDEX IF NOT EXISTS idx_job_events_job_time ON job_events USING btree (job_id, created_at);
CREATE INDEX IF NOT EXISTS idx_job_steps_job ON job_steps USING btree (job_id, step_order);
CREATE INDEX IF NOT EXISTS idx_job_targets_device_lock ON job_targets USING btree (target_type, target_id, status);
CREATE INDEX IF NOT EXISTS idx_job_targets_job_status ON job_targets USING btree (job_id, status);
CREATE INDEX IF NOT EXISTS idx_jobs_created_at ON jobs USING btree (created_at DESC);
CREATE INDEX IF NOT EXISTS idx_jobs_device_id ON jobs USING btree (device_id);
CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs USING btree (status);
CREATE INDEX IF NOT EXISTS ix_kb_alias_tenant_model ON kb_product_alias USING btree (tenant_id, product_model_id, status);
CREATE INDEX IF NOT EXISTS ix_kb_family_tenant_vendor ON kb_product_family USING btree (tenant_id, vendor_id, status);
CREATE INDEX IF NOT EXISTS ix_kb_model_tenant_series ON kb_product_model USING btree (tenant_id, series_id);
CREATE INDEX IF NOT EXISTS ix_kb_model_tenant_status ON kb_product_model USING btree (tenant_id, status);
CREATE INDEX IF NOT EXISTS ix_kb_series_tenant_family ON kb_product_series USING btree (tenant_id, family_id, status);
CREATE INDEX IF NOT EXISTS ix_kb_vendor_tenant_status ON kb_vendor USING btree (tenant_id, status);
CREATE INDEX IF NOT EXISTS idx_librenms_bindings_device ON librenms_device_bindings USING btree (device_id);
CREATE INDEX IF NOT EXISTS idx_librenms_bindings_instance_sync_state ON librenms_device_bindings USING btree (instance_id, desired_state, sync_status);
CREATE INDEX IF NOT EXISTS idx_librenms_bindings_poller_group ON librenms_device_bindings USING btree (instance_id, poller_group, desired_state);
CREATE INDEX IF NOT EXISTS idx_librenms_bindings_tenant_asset_device ON librenms_device_bindings USING btree (tenant_id, asset_id, device_id);
CREATE UNIQUE INDEX IF NOT EXISTS uq_librenms_bindings_native_device ON librenms_device_bindings USING btree (instance_id, librenms_device_id) WHERE (librenms_device_id IS NOT NULL);
CREATE INDEX IF NOT EXISTS idx_librenms_instances_enabled_health ON librenms_instances USING btree (enabled, health_state, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_links_last_seen ON links USING btree (last_seen);
CREATE UNIQUE INDEX IF NOT EXISTS idx_links_link_key ON links USING btree (link_key);
CREATE INDEX IF NOT EXISTS idx_links_source_target ON links USING btree (source_device_id, target_device_id);
CREATE INDEX IF NOT EXISTS idx_locations_site_parent ON locations USING btree (site_id, parent_id);
CREATE INDEX IF NOT EXISTS idx_locations_site_type ON locations USING btree (site_id, location_type);
CREATE INDEX IF NOT EXISTS idx_locations_tenant_site ON locations USING btree (tenant_id, site_id);
CREATE INDEX IF NOT EXISTS ix_locator_global_access_lease ON locator_global_access_slots USING btree (purpose, lease_until);
CREATE INDEX IF NOT EXISTS ix_locator_history_retention ON locator_history USING btree (retain_until);
CREATE INDEX IF NOT EXISTS ix_locator_history_target ON locator_history USING btree (tenant_id, scope_hash, target_ip, generated_at DESC);
CREATE INDEX IF NOT EXISTS ix_locator_outbox_claim ON locator_invalidation_outbox USING btree (status, available_at, created_at);
CREATE INDEX IF NOT EXISTS ix_locator_observations_freshness ON locator_observations USING btree (fresh_until, retain_until);
CREATE INDEX IF NOT EXISTS ix_locator_observations_lookup ON locator_observations USING btree (tenant_id, scope_hash, observation_kind, device_id, vrf_name, target_ip, target_mac);
CREATE INDEX IF NOT EXISTS ix_locator_tasks_claim ON locator_query_tasks USING btree (status, available_at, priority, id);
CREATE INDEX IF NOT EXISTS ix_locator_tasks_device ON locator_query_tasks USING btree (device_id, operation, status, available_at);
CREATE INDEX IF NOT EXISTS ix_locator_tasks_lease ON locator_query_tasks USING btree (status, lease_until);
CREATE INDEX IF NOT EXISTS ix_locator_tasks_terminal_retention ON locator_query_tasks USING btree (completed_at) WHERE (status = ANY (ARRAY['succeeded'::text, 'failed'::text, 'cancelled'::text, 'expired'::text]));
CREATE INDEX IF NOT EXISTS ix_locator_run_tasks_task ON locator_run_tasks USING btree (task_id, status);
CREATE INDEX IF NOT EXISTS ix_locator_runs_claim ON locator_runs USING btree (status, deadline_at, lease_until, created_at);
CREATE INDEX IF NOT EXISTS ix_locator_runs_owner_status ON locator_runs USING btree (owner_id, status, created_at DESC);
CREATE INDEX IF NOT EXISTS ix_locator_runs_scope_target ON locator_runs USING btree (tenant_id, scope_hash, target_ip, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_mac_change_ip ON mac_change_log USING btree (ip);
CREATE INDEX IF NOT EXISTS idx_mac_change_time ON mac_change_log USING btree (detected_at DESC);
CREATE INDEX IF NOT EXISTS idx_mac_address ON mac_table USING btree (mac_address);
CREATE INDEX IF NOT EXISTS idx_mac_device_vlan ON mac_table USING btree (device_id, vlan_id);
CREATE INDEX IF NOT EXISTS idx_monitoring_assignments_asset ON monitoring_collection_assignments USING btree (asset_id, enabled);
CREATE INDEX IF NOT EXISTS idx_monitoring_assignments_collector ON monitoring_collection_assignments USING btree (collector_id, enabled);
CREATE INDEX IF NOT EXISTS idx_monitoring_incident_alerts_alert ON monitoring_incident_alerts USING btree (alert_id);
CREATE INDEX IF NOT EXISTS idx_monitoring_incident_timeline_incident ON monitoring_incident_timeline USING btree (incident_id, created_at);
CREATE INDEX IF NOT EXISTS idx_monitoring_incidents_site ON monitoring_incidents USING btree (site, status);
CREATE INDEX IF NOT EXISTS idx_monitoring_incidents_status ON monitoring_incidents USING btree (status, updated_at);
CREATE INDEX IF NOT EXISTS idx_monitoring_shadow_asset_metric ON monitoring_shadow_comparisons USING btree (asset_id, metric_key, sampled_at);
CREATE INDEX IF NOT EXISTS idx_monitoring_snapshots_lkg ON monitoring_target_snapshots USING btree (collector_id, is_last_known_good);
CREATE INDEX IF NOT EXISTS idx_neighbors_device ON neighbor_table USING btree (device_id);
CREATE INDEX IF NOT EXISTS idx_neighbors_name ON neighbor_table USING btree (neighbor_hostname);
CREATE INDEX IF NOT EXISTS ix_device_access_slots_lease ON network_device_access_slots USING btree (canonical_device_id, purpose, lease_until);
CREATE INDEX IF NOT EXISTS idx_network_endpoints_active_seen_ip ON network_endpoints USING btree (is_active, last_seen, ip);
CREATE INDEX IF NOT EXISTS ix_network_global_access_lease ON network_global_access_slots USING btree (purpose, lease_until);
CREATE INDEX IF NOT EXISTS idx_notification_smtp_configs_tenant ON notification_smtp_configs USING btree (tenant_id, enabled);
CREATE INDEX IF NOT EXISTS idx_nsot_collection_templates_builtin ON nsot_collection_templates USING btree (builtin, updated_at);
CREATE INDEX IF NOT EXISTS idx_odf_frames_site_id ON odf_frames USING btree (site_id);
CREATE INDEX IF NOT EXISTS idx_odf_ports_a_device ON odf_ports USING btree (a_device_id);
CREATE INDEX IF NOT EXISTS idx_odf_ports_frame_tray_port ON odf_ports USING btree (frame_id, tray_no, port_no);
CREATE INDEX IF NOT EXISTS idx_odf_ports_status ON odf_ports USING btree (frame_id, status);
CREATE INDEX IF NOT EXISTS idx_odf_ports_z_device ON odf_ports USING btree (z_device_id);
CREATE INDEX IF NOT EXISTS idx_odf_ports_z_odf ON odf_ports USING btree (z_odf_frame_id, z_odf_port_code);
CREATE INDEX IF NOT EXISTS idx_odf_trays_frame_no ON odf_trays USING btree (frame_id, tray_no);
CREATE INDEX IF NOT EXISTS ix_official_source_suggestion_tenant_status ON official_source_suggestion USING btree (tenant_id, status, updated_at);
CREATE INDEX IF NOT EXISTS ix_official_source_suggestion_trace ON official_source_suggestion USING btree (tenant_id, trace_id);
CREATE INDEX IF NOT EXISTS ix_outbound_ip_events_node_time ON outbound_egress_ip_events USING btree (node_id, observed_at);
CREATE INDEX IF NOT EXISTS ix_outbound_results_run ON outbound_probe_results USING btree (run_id);
CREATE INDEX IF NOT EXISTS ix_outbound_results_target_time ON outbound_probe_results USING btree (target_id, sampled_at);
CREATE INDEX IF NOT EXISTS ix_outbound_runs_node_time ON outbound_probe_runs USING btree (node_id, finished_at);
CREATE INDEX IF NOT EXISTS ix_outbound_samples_time ON outbound_probe_samples USING btree ("timestamp");
CREATE INDEX IF NOT EXISTS idx_outbound_probe_targets_tenant_id ON outbound_probe_targets USING btree (tenant_id);
CREATE INDEX IF NOT EXISTS idx_pam_req_asset ON pam_access_requests USING btree (asset_id);
CREATE INDEX IF NOT EXISTS idx_pam_req_status ON pam_access_requests USING btree (status);
CREATE INDEX IF NOT EXISTS ix_pam_approvals_scope ON pam_approval_requests USING btree (tenant_id, state, created_at);
CREATE INDEX IF NOT EXISTS ix_pam_batch_scope ON pam_batch_operations USING btree (tenant_id, state, created_at);
CREATE INDEX IF NOT EXISTS ix_pam_behavior_scope ON pam_behavior_flags USING btree (tenant_id, state, created_at);
CREATE INDEX IF NOT EXISTS ix_pam_break_glass_review ON pam_break_glass_events USING btree (tenant_id, post_review_state, created_at);
CREATE INDEX IF NOT EXISTS ix_pam_transactions_device ON pam_change_transactions USING btree (tenant_id, device_id, state);
CREATE INDEX IF NOT EXISTS ix_pam_command_session_index ON pam_command_events USING btree (session_id, command_index);
CREATE INDEX IF NOT EXISTS ix_pam_command_outputs_event ON pam_command_outputs USING btree (command_event_id);
CREATE INDEX IF NOT EXISTS ix_pam_deferred_due ON pam_deferred_actions USING btree (tenant_id, state, execute_at);
CREATE INDEX IF NOT EXISTS ix_pam_external_queue ON pam_external_events USING btree (tenant_id, state, created_at);
CREATE INDEX IF NOT EXISTS ix_pam_transfers_session ON pam_file_transfer_events USING btree (session_id, created_at);
CREATE INDEX IF NOT EXISTS ix_pam_jit_scope ON pam_jit_grants USING btree (tenant_id, subject_user_id, state, ends_at);
CREATE INDEX IF NOT EXISTS ix_pam_operation_tenant_created ON pam_operation_events USING btree (tenant_id, created_at);
CREATE INDEX IF NOT EXISTS ix_pam_policy_session ON pam_policy_events USING btree (session_id, created_at);
CREATE INDEX IF NOT EXISTS ix_pam_checkpoint_transaction ON pam_rollback_checkpoints USING btree (tenant_id, change_transaction_id, updated_at);
CREATE INDEX IF NOT EXISTS ix_pam_interventions_session ON pam_session_interventions USING btree (session_id, created_at);
CREATE INDEX IF NOT EXISTS idx_pam_session_tokens_asset_id ON pam_session_tokens USING btree (asset_id);
CREATE INDEX IF NOT EXISTS idx_pam_token_exp ON pam_session_tokens USING btree (expires_at);
CREATE INDEX IF NOT EXISTS idx_pam_sessions_asset ON pam_sessions USING btree (asset_id);
CREATE INDEX IF NOT EXISTS idx_pam_sessions_created ON pam_sessions USING btree (created_at);
CREATE INDEX IF NOT EXISTS idx_pam_sessions_remote_desktop_lease ON pam_sessions USING btree (status, remote_desktop_lease_until) WHERE (remote_desktop_protocol <> ''::text);
CREATE INDEX IF NOT EXISTS idx_pam_sessions_status ON pam_sessions USING btree (status);
CREATE INDEX IF NOT EXISTS idx_pam_sessions_storage_config ON pam_sessions USING btree (storage_config_id);
CREATE INDEX IF NOT EXISTS idx_pam_sessions_storage_status ON pam_sessions USING btree (storage_status, storage_updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_pam_sessions_user ON pam_sessions USING btree (requester_username);
CREATE INDEX IF NOT EXISTS ix_pam_sessions_tenant_created ON pam_sessions USING btree (tenant_id, created_at);
CREATE UNIQUE INDEX IF NOT EXISTS uq_pam_sessions_client_request ON pam_sessions USING btree (requester_username, session_kind, client_request_id) WHERE (client_request_id <> ''::text);
CREATE UNIQUE INDEX IF NOT EXISTS uq_pam_sessions_remote_desktop_ticket_hash ON pam_sessions USING btree (remote_desktop_ticket_hash) WHERE (remote_desktop_ticket_hash <> ''::text);
CREATE INDEX IF NOT EXISTS ix_pam_tacacs_event ON pam_tacacs_reconciliations USING btree (tenant_id, created_at);
CREATE INDEX IF NOT EXISTS ix_parser_template_audit_template ON parser_template_audit_logs USING btree (template_id, created_at);
CREATE INDEX IF NOT EXISTS ix_parser_template_audit_version ON parser_template_audit_logs USING btree (version_id, created_at);
CREATE INDEX IF NOT EXISTS ix_parser_template_versions_created_at ON parser_template_versions USING btree (created_at);
CREATE INDEX IF NOT EXISTS ix_parser_templates_created_at ON parser_templates USING btree (created_at);
CREATE UNIQUE INDEX IF NOT EXISTS uq_parser_templates_system_profile_code ON parser_templates USING btree (platform_code, COALESCE(platform_profile_id, ''::text), template_code) WHERE (tenant_id IS NULL);
CREATE UNIQUE INDEX IF NOT EXISTS uq_parser_templates_tenant_code ON parser_templates USING btree (tenant_id, platform_code, template_code) WHERE (tenant_id IS NOT NULL);
CREATE INDEX IF NOT EXISTS ix_parser_test_samples_created_at ON parser_test_samples USING btree (created_at);
CREATE INDEX IF NOT EXISTS ix_parser_test_samples_output_expiry ON parser_test_samples USING btree (raw_output_expires_at);
CREATE INDEX IF NOT EXISTS idx_pwd_reset_username ON password_reset_codes USING btree (username);
CREATE INDEX IF NOT EXISTS idx_path_meas_ips ON path_measurements USING btree (src_ip, dst_ip);
CREATE INDEX IF NOT EXISTS idx_path_meas_trace ON path_measurements USING btree (trace_id);
CREATE INDEX IF NOT EXISTS idx_perf_device_metric ON performance_metrics USING btree (device_id, metric_name);
CREATE INDEX IF NOT EXISTS idx_perf_timestamp ON performance_metrics USING btree ("timestamp");
CREATE UNIQUE INDEX IF NOT EXISTS idx_asset_tag ON physical_assets USING btree (asset_tag) WHERE (asset_tag <> ''::text);
CREATE INDEX IF NOT EXISTS idx_asset_type ON physical_assets USING btree (asset_type);
CREATE INDEX IF NOT EXISTS idx_physical_assets_site_id ON physical_assets USING btree (site_id);
CREATE UNIQUE INDEX IF NOT EXISTS uq_physical_assets_asset_tag_ci ON physical_assets USING btree (lower(TRIM(BOTH FROM asset_tag))) WHERE (TRIM(BOTH FROM COALESCE(asset_tag, ''::text)) <> ''::text);
CREATE UNIQUE INDEX IF NOT EXISTS uq_physical_assets_hostname_ci ON physical_assets USING btree (lower(TRIM(BOTH FROM hostname))) WHERE (TRIM(BOTH FROM COALESCE(hostname, ''::text)) <> ''::text);
CREATE UNIQUE INDEX IF NOT EXISTS uq_physical_assets_management_ip_ci ON physical_assets USING btree (lower(TRIM(BOTH FROM management_ip))) WHERE (TRIM(BOTH FROM COALESCE(management_ip, ''::text)) <> ''::text);
CREATE INDEX IF NOT EXISTS ix_platform_action_runs_failure_time ON platform_action_runs USING btree (status, error_code, created_at DESC);
CREATE INDEX IF NOT EXISTS ix_platform_action_runs_profile_time ON platform_action_runs USING btree (platform_profile_id, created_at DESC);
CREATE INDEX IF NOT EXISTS ix_platform_action_runs_release_time ON platform_action_runs USING btree (platform_release_id, created_at DESC);
CREATE INDEX IF NOT EXISTS ix_platform_identification_conflicts_device ON platform_identification_conflicts USING btree (device_id, status, updated_at);
CREATE INDEX IF NOT EXISTS ix_platform_identification_conflicts_scope ON platform_identification_conflicts USING btree (tenant_id, status, updated_at);
CREATE UNIQUE INDEX IF NOT EXISTS uq_platform_identification_conflict_open ON platform_identification_conflicts USING btree (device_id, conflict_fingerprint, status);
CREATE INDEX IF NOT EXISTS ix_platform_identification_rules_created_at ON platform_identification_rules USING btree (created_at);
CREATE INDEX IF NOT EXISTS ix_platform_profiles_created_at ON platform_profiles USING btree (created_at);
CREATE INDEX IF NOT EXISTS ix_platform_profiles_current_release ON platform_profiles USING btree (current_release_id);
CREATE UNIQUE INDEX IF NOT EXISTS uq_platform_profiles_system_code ON platform_profiles USING btree (platform_code) WHERE ((tenant_id IS NULL) AND (source = 'SYSTEM'::text));
CREATE UNIQUE INDEX IF NOT EXISTS uq_platform_profiles_tenant_code ON platform_profiles USING btree (tenant_id, platform_code) WHERE (tenant_id IS NOT NULL);
CREATE INDEX IF NOT EXISTS ix_platform_release_actions_created_at ON platform_release_actions USING btree (created_at);
CREATE INDEX IF NOT EXISTS ix_platform_release_audit_logs_created_at ON platform_release_audit_logs USING btree (created_at);
CREATE INDEX IF NOT EXISTS ix_platform_releases_created_at ON platform_releases USING btree (created_at);
CREATE UNIQUE INDEX IF NOT EXISTS uq_platform_releases_one_published ON platform_releases USING btree (profile_id) WHERE (status = 'PUBLISHED'::text);
CREATE INDEX IF NOT EXISTS ix_playbook_execution_approvals_execution ON playbook_execution_approvals USING btree (execution_id, status);
CREATE INDEX IF NOT EXISTS ix_playbook_execution_approvals_tenant ON playbook_execution_approvals USING btree (tenant_id, created_at);
CREATE INDEX IF NOT EXISTS idx_playbook_executions_created_at ON playbook_executions USING btree (created_at DESC);
CREATE INDEX IF NOT EXISTS idx_playbook_executions_scenario ON playbook_executions USING btree (scenario_id);
CREATE INDEX IF NOT EXISTS idx_playbook_executions_status ON playbook_executions USING btree (status);
CREATE INDEX IF NOT EXISTS ix_playbook_executions_output_expiry ON playbook_executions USING btree (raw_output_expires_at);
CREATE INDEX IF NOT EXISTS ix_playbook_executions_tenant_created ON playbook_executions USING btree (tenant_id, created_at);
CREATE INDEX IF NOT EXISTS ix_playbook_executions_version ON playbook_executions USING btree (playbook_version_id);
CREATE INDEX IF NOT EXISTS ix_playbook_release_audit_logs_created_at ON playbook_release_audit_logs USING btree (created_at);
CREATE INDEX IF NOT EXISTS ix_playbook_versions_checksum ON playbook_versions USING btree (checksum);
CREATE INDEX IF NOT EXISTS ix_playbook_versions_playbook ON playbook_versions USING btree (playbook_id, version_number);
CREATE INDEX IF NOT EXISTS ix_playbook_versions_status ON playbook_versions USING btree (playbook_id, tenant_id, status);
CREATE INDEX IF NOT EXISTS idx_prefix_class_history_prefix ON prefix_classification_history USING btree (prefix_id, created_at);
CREATE INDEX IF NOT EXISTS idx_prefix_observations_active ON prefix_observations USING btree (prefix_id, is_active, last_seen_at);
CREATE UNIQUE INDEX IF NOT EXISTS uq_prefix_observation_identity ON prefix_observations USING btree (prefix_id, source_device_id, source_type, observed_value);
CREATE INDEX IF NOT EXISTS idx_prefixes_address_space ON prefixes USING btree (address_space_id, prefix_cidr);
CREATE INDEX IF NOT EXISTS idx_prefixes_cidr_gist ON prefixes USING gist (prefix_cidr inet_ops);
CREATE INDEX IF NOT EXISTS idx_prefixes_gateway_device_id ON prefixes USING btree (gateway_device_id);
CREATE INDEX IF NOT EXISTS idx_prefixes_gateway_interface_id ON prefixes USING btree (gateway_interface_id);
CREATE INDEX IF NOT EXISTS idx_prefixes_prefix ON prefixes USING btree (prefix);
CREATE INDEX IF NOT EXISTS idx_prefixes_site_status_prefix ON prefixes USING btree (site_id, status, prefix);
CREATE INDEX IF NOT EXISTS idx_prefixes_tenant ON prefixes USING btree (tenant_id);
CREATE INDEX IF NOT EXISTS idx_prefixes_vrf_prefix ON prefixes USING btree (vrf_id, prefix);
CREATE UNIQUE INDEX IF NOT EXISTS uq_prefixes_address_space_cidr ON prefixes USING btree (address_space_id, prefix_cidr) WHERE ((address_space_id IS NOT NULL) AND (prefix_cidr IS NOT NULL));
CREATE UNIQUE INDEX IF NOT EXISTS uq_prefixes_legacy_scope_cidr ON prefixes USING btree (COALESCE(tenant_id, 'tenant-default'::text), COALESCE(vrf_id, ''::text), COALESCE(site_id, ''::text), prefix_cidr) WHERE ((address_space_id IS NULL) AND (prefix_cidr IS NOT NULL));
CREATE INDEX IF NOT EXISTS idx_protocol_peer_state_device_metric ON protocol_peer_state USING btree (device_id, metric_type);
CREATE INDEX IF NOT EXISTS ix_rack_quality_code_status ON rack_data_quality_issues USING btree (issue_code, status, detected_at);
CREATE INDEX IF NOT EXISTS ix_rack_quality_entity ON rack_data_quality_issues USING btree (entity_type, entity_id, status);
CREATE INDEX IF NOT EXISTS idx_rack_devices_asset_id ON rack_devices USING btree (asset_id);
CREATE INDEX IF NOT EXISTS idx_rack_devices_device_type_id ON rack_devices USING btree (device_type_id);
CREATE INDEX IF NOT EXISTS idx_rack_devices_rack_asset ON rack_devices USING btree (rack_id, asset_id);
CREATE INDEX IF NOT EXISTS idx_rack_devices_rack_id ON rack_devices USING btree (rack_id);
CREATE INDEX IF NOT EXISTS ix_rack_devices_asset_id ON rack_devices USING btree (asset_id);
CREATE INDEX IF NOT EXISTS ix_rack_devices_device_type_id ON rack_devices USING btree (device_type_id);
CREATE INDEX IF NOT EXISTS ix_rack_devices_rack_position_u ON rack_devices USING btree (rack_id, "position", start_u);
CREATE INDEX IF NOT EXISTS ix_rack_devices_stack_member_id ON rack_devices USING btree (stack_member_id);
CREATE UNIQUE INDEX IF NOT EXISTS uq_rack_devices_stack_member ON rack_devices USING btree (stack_member_id) WHERE ((stack_member_id IS NOT NULL) AND (btrim(stack_member_id) <> ''::text));
CREATE UNIQUE INDEX IF NOT EXISTS uq_rack_devices_standalone_asset ON rack_devices USING btree (asset_id) WHERE ((asset_id IS NOT NULL) AND (btrim(asset_id) <> ''::text) AND ((stack_member_id IS NULL) OR (btrim(stack_member_id) = ''::text)));
CREATE INDEX IF NOT EXISTS idx_rack_types_name ON rack_types USING btree (name);
CREATE INDEX IF NOT EXISTS idx_racks_location_id ON racks USING btree (location_id);
CREATE UNIQUE INDEX IF NOT EXISTS idx_racks_name_dc ON racks USING btree (name, datacenter);
CREATE INDEX IF NOT EXISTS idx_racks_site_floor ON racks USING btree (site_id, floor);
CREATE INDEX IF NOT EXISTS idx_racks_site_id ON racks USING btree (site_id);
CREATE INDEX IF NOT EXISTS idx_racks_summary_scope ON racks USING btree (site_id, floor, room, "row", status);
CREATE INDEX IF NOT EXISTS idx_reconciliation_actions_finding ON reconciliation_actions USING btree (finding_id);
CREATE INDEX IF NOT EXISTS idx_reconciliation_findings_run_status ON reconciliation_findings USING btree (run_id, status);
CREATE INDEX IF NOT EXISTS idx_reconciliation_findings_type ON reconciliation_findings USING btree (finding_type);
CREATE INDEX IF NOT EXISTS idx_route_cache_device_prefix ON route_cache USING btree (device_id, prefix);
CREATE INDEX IF NOT EXISTS idx_routes_destination ON route_table USING btree (destination);
CREATE INDEX IF NOT EXISTS idx_routes_device_vrf ON route_table USING btree (device_id, vrf_name);
CREATE INDEX IF NOT EXISTS idx_routing_neigh_device ON routing_neighbors USING btree (device_id);
CREATE INDEX IF NOT EXISTS idx_routing_neigh_proto ON routing_neighbors USING btree (protocol);
CREATE INDEX IF NOT EXISTS idx_saved_config_searches_owner ON saved_config_searches USING btree (owner_username, updated_at);
CREATE INDEX IF NOT EXISTS ix_scheduled_job_grants_job_version ON scheduled_job_authorization_grants USING btree (job_id, version DESC);
CREATE INDEX IF NOT EXISTS ix_scheduled_job_grants_status_expiry ON scheduled_job_authorization_grants USING btree (status, valid_until);
CREATE INDEX IF NOT EXISTS ix_scheduled_job_runs_job_schedule ON scheduled_job_runs USING btree (job_id, scheduled_for DESC, run_id DESC);
CREATE INDEX IF NOT EXISTS ix_scheduled_job_runs_status_started ON scheduled_job_runs USING btree (status, started_at);
CREATE UNIQUE INDEX IF NOT EXISTS uq_scheduled_job_run_one_running_per_job ON scheduled_job_runs USING btree (job_id) WHERE (status = 'running'::text);
CREATE INDEX IF NOT EXISTS idx_scheduled_jobs_enabled ON scheduled_jobs USING btree (enabled);
CREATE INDEX IF NOT EXISTS idx_scheduled_jobs_job_type ON scheduled_jobs USING btree (job_type);
CREATE INDEX IF NOT EXISTS idx_scheduled_jobs_status ON scheduled_jobs USING btree (status);
CREATE INDEX IF NOT EXISTS idx_scheduler_locks_expires ON scheduler_locks USING btree (expires_at);
CREATE INDEX IF NOT EXISTS idx_scripts_status ON scripts USING btree (status);
CREATE INDEX IF NOT EXISTS idx_scripts_updated_at ON scripts USING btree (updated_at DESC);
CREATE INDEX IF NOT EXISTS ix_scripts_tenant_status ON scripts USING btree (tenant_id, status);
CREATE INDEX IF NOT EXISTS ix_service_catalog_active ON service_catalog_items USING btree (tenant_id, active, name);
CREATE INDEX IF NOT EXISTS ix_service_request_change_order_links_change_order ON service_request_change_order_links USING btree (change_order_id);
CREATE INDEX IF NOT EXISTS ix_service_request_events_request ON service_request_events USING btree (request_id, created_at, id);
CREATE INDEX IF NOT EXISTS ix_service_requests_group ON service_requests USING btree (assignment_group_id, status, updated_at DESC);
CREATE INDEX IF NOT EXISTS ix_service_requests_queue ON service_requests USING btree (tenant_id, status, updated_at DESC);
CREATE INDEX IF NOT EXISTS ix_service_requests_requester ON service_requests USING btree (requester_id, status, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_sessions_created_at ON sessions USING btree (created_at);
CREATE INDEX IF NOT EXISTS idx_sites_tenant ON sites USING btree (tenant_id);
CREATE INDEX IF NOT EXISTS idx_snmp_device_discoveries_identity ON snmp_device_discoveries USING btree (vendor, platform, model);
CREATE INDEX IF NOT EXISTS idx_snmp_device_discoveries_status ON snmp_device_discoveries USING btree (status, updated_at);
CREATE INDEX IF NOT EXISTS idx_snmp_hw_capabilities_device_status ON snmp_hardware_capabilities USING btree (device_id, last_status, component_class);
CREATE INDEX IF NOT EXISTS idx_snmp_hw_discovery_runs_device_time ON snmp_hardware_discovery_runs USING btree (device_id, started_at DESC);
CREATE INDEX IF NOT EXISTS idx_snmp_hw_discovery_runs_scope_time ON snmp_hardware_discovery_runs USING btree (device_id, source_type, component_class, started_at DESC);
CREATE INDEX IF NOT EXISTS idx_snmp_hw_sensors_device_class_state ON snmp_hardware_sensors USING btree (device_id, component_class, lifecycle_status, enabled);
CREATE INDEX IF NOT EXISTS idx_snmp_hw_sensors_native_poll ON snmp_hardware_sensors USING btree (device_id, data_origin, last_sample_at DESC);
CREATE INDEX IF NOT EXISTS idx_snmp_hw_sensors_scope_state ON snmp_hardware_sensors USING btree (device_id, source_type, component_class, lifecycle_status);
CREATE UNIQUE INDEX IF NOT EXISTS uq_snmp_hw_native_entity_measurement ON snmp_hardware_sensors USING btree (native_instance_id, native_device_id, native_entity_id, component_class, measurement_type, series_variant) WHERE (data_origin = 'librenms_native'::text);
CREATE INDEX IF NOT EXISTS idx_snmp_interface_counter_samples_ts ON snmp_interface_counter_samples USING btree (sampled_at);
CREATE INDEX IF NOT EXISTS idx_snmp_librenms_rules_vendor_platform ON snmp_librenms_rules USING btree (vendor, platform, rule_status);
CREATE INDEX IF NOT EXISTS idx_snmp_counter_samples_ts ON snmp_metric_counter_samples USING btree (sampled_at);
CREATE INDEX IF NOT EXISTS idx_snmp_metric_profiles_model ON snmp_metric_profiles USING btree (vendor_key, model_key);
CREATE INDEX IF NOT EXISTS idx_snmp_metric_profiles_scope ON snmp_metric_profiles USING btree (vendor_key, platform_key, model_key, scope_priority);
CREATE INDEX IF NOT EXISTS idx_snmp_metric_profiles_source ON snmp_metric_profiles USING btree (source, official_preset_id);
CREATE INDEX IF NOT EXISTS idx_snmp_mib_items_hash ON snmp_mib_import_items USING btree (sha256);
CREATE INDEX IF NOT EXISTS idx_snmp_mib_items_run ON snmp_mib_import_items USING btree (run_id, status);
CREATE INDEX IF NOT EXISTS idx_snmp_mib_items_source_path ON snmp_mib_import_items USING btree (source_id, relative_path);
CREATE INDEX IF NOT EXISTS idx_snmp_mib_items_vendor ON snmp_mib_import_items USING btree (vendor_key, status);
CREATE INDEX IF NOT EXISTS idx_snmp_mib_runs_source ON snmp_mib_import_runs USING btree (source_id, started_at);
CREATE INDEX IF NOT EXISTS idx_snmp_mib_runs_status ON snmp_mib_import_runs USING btree (status, started_at);
CREATE INDEX IF NOT EXISTS idx_snmp_mib_nodes_mib ON snmp_mib_nodes USING btree (mib_id);
CREATE INDEX IF NOT EXISTS idx_snmp_mib_nodes_name ON snmp_mib_nodes USING btree (node_name);
CREATE INDEX IF NOT EXISTS idx_snmp_mib_nodes_name_lower ON snmp_mib_nodes USING btree (lower(node_name));
CREATE INDEX IF NOT EXISTS idx_snmp_mib_nodes_oid ON snmp_mib_nodes USING btree (oid);
CREATE INDEX IF NOT EXISTS idx_snmp_mib_sources_lookup ON snmp_mib_sources USING btree (source_type, source_name, source_commit);
CREATE UNIQUE INDEX IF NOT EXISTS idx_snmp_mibs_builtin_identity ON snmp_mibs USING btree (lower(TRIM(BOTH FROM name)), lower(TRIM(BOTH FROM vendor)), lower(TRIM(BOTH FROM filename))) WHERE ((source_type = 'builtin'::text) AND (is_active = 1));
CREATE UNIQUE INDEX IF NOT EXISTS idx_snmp_mibs_librenms_path ON snmp_mibs USING btree (source_id, relative_path) WHERE ((source_type = 'librenms'::text) AND (is_active = 1) AND (relative_path <> ''::text));
CREATE INDEX IF NOT EXISTS idx_snmp_mibs_module_name ON snmp_mibs USING btree (name);
CREATE INDEX IF NOT EXISTS idx_snmp_mibs_parse_status ON snmp_mibs USING btree (parse_status, is_active);
CREATE INDEX IF NOT EXISTS idx_snmp_mibs_sha256 ON snmp_mibs USING btree (sha256);
CREATE INDEX IF NOT EXISTS idx_snmp_mibs_source_path ON snmp_mibs USING btree (source_id, relative_path);
CREATE INDEX IF NOT EXISTS idx_snmp_mibs_vendor ON snmp_mibs USING btree (vendor);
CREATE INDEX IF NOT EXISTS idx_snmp_module_variants_module ON snmp_module_variants USING btree (module_id);
CREATE INDEX IF NOT EXISTS idx_snmp_module_variants_scope ON snmp_module_variants USING btree (module_id, status, enabled);
CREATE INDEX IF NOT EXISTS idx_spatial_change_log_entity ON spatial_change_log USING btree (entity_type, entity_id, occurred_at);
CREATE INDEX IF NOT EXISTS idx_spatial_layout_items_plan ON spatial_layout_items USING btree (plan_id);
CREATE INDEX IF NOT EXISTS idx_spatial_layout_items_rack ON spatial_layout_items USING btree (rack_id);
CREATE UNIQUE INDEX IF NOT EXISTS uq_spatial_layout_items_auth_rack ON spatial_layout_items USING btree (rack_id) WHERE ((rack_id IS NOT NULL) AND (TRIM(BOTH FROM rack_id) <> ''::text) AND (is_authoritative = 1));
CREATE INDEX IF NOT EXISTS idx_spatial_plans_site ON spatial_plans USING btree (site_id, plan_kind);
CREATE UNIQUE INDEX IF NOT EXISTS uq_storage_provider_configs_default ON storage_provider_configs USING btree (is_default) WHERE is_default;
CREATE INDEX IF NOT EXISTS idx_storage_usage_bindings_provider ON storage_usage_bindings USING btree (provider_id);
CREATE INDEX IF NOT EXISTS idx_tag_history_resource ON tag_assignment_history USING btree (resource_type, resource_id);
CREATE INDEX IF NOT EXISTS idx_tag_history_tag ON tag_assignment_history USING btree (tag_id);
CREATE INDEX IF NOT EXISTS idx_tag_assignments_resource ON tag_assignments USING btree (resource_type, resource_id);
CREATE INDEX IF NOT EXISTS idx_tag_assignments_source ON tag_assignments USING btree (source_type);
CREATE INDEX IF NOT EXISTS idx_tag_assignments_tag ON tag_assignments USING btree (tag_id);
CREATE INDEX IF NOT EXISTS idx_tag_definitions_active ON tag_definitions USING btree (is_active);
CREATE INDEX IF NOT EXISTS idx_tag_definitions_category ON tag_definitions USING btree (category);
CREATE INDEX IF NOT EXISTS idx_tag_definitions_source ON tag_definitions USING btree (source_type);
CREATE INDEX IF NOT EXISTS ix_telemetry_config_jobs_queue ON telemetry_config_jobs USING btree (state, next_retry_at, created_at);
CREATE INDEX IF NOT EXISTS ix_telemetry_config_jobs_tenant_created ON telemetry_config_jobs USING btree (tenant_id, created_at DESC);
CREATE INDEX IF NOT EXISTS ix_telemetry_device_configs_collector_enabled ON telemetry_device_configs USING btree (collector_id, enabled, tenant_id);
CREATE INDEX IF NOT EXISTS ix_telemetry_subscriptions_tenant_enabled ON telemetry_subscriptions USING btree (tenant_id, desired_enabled, config_id);
CREATE UNIQUE INDEX IF NOT EXISTS uq_telemetry_subscriptions_config_name_active ON telemetry_subscriptions USING btree (config_id, name) WHERE (deleted_at IS NULL);
CREATE UNIQUE INDEX IF NOT EXISTS uq_telemetry_tls_profiles_tenant_name ON telemetry_tls_profiles USING btree (tenant_id, lower(btrim(name)));
CREATE INDEX IF NOT EXISTS ix_ticket_assignment_group_members_user ON ticket_assignment_group_members USING btree (user_id, group_id);
CREATE UNIQUE INDEX IF NOT EXISTS uq_ticket_assignment_groups_tenant_name ON ticket_assignment_groups USING btree (tenant_id, lower(name));
CREATE INDEX IF NOT EXISTS ix_ticket_notification_attempts_outbox ON ticket_notification_attempts USING btree (outbox_id, attempt_no, created_at);
CREATE INDEX IF NOT EXISTS ix_ticket_notification_ready ON ticket_notification_outbox USING btree (status, available_at, created_at);
CREATE INDEX IF NOT EXISTS ix_ticket_notification_source ON ticket_notification_outbox USING btree (source_type, incident_ticket_id, service_request_id, created_at DESC);
CREATE INDEX IF NOT EXISTS ix_ticket_sla_due ON ticket_sla_clocks USING btree (status, deadline_at) WHERE (status = 'running'::text);
CREATE INDEX IF NOT EXISTS ix_ticket_sla_incident ON ticket_sla_clocks USING btree (incident_ticket_id, kind);
CREATE INDEX IF NOT EXISTS ix_ticket_sla_service_request ON ticket_sla_clocks USING btree (service_request_id, kind);
CREATE INDEX IF NOT EXISTS ix_ticket_sla_events_clock ON ticket_sla_events USING btree (clock_id, created_at, id);
CREATE INDEX IF NOT EXISTS ix_topology_change_events_entity ON topology_change_events USING btree (entity_type, entity_id, created_at);
CREATE INDEX IF NOT EXISTS ix_topology_device_icon_overrides_type ON topology_device_icon_overrides USING btree (device_type, device_id);
CREATE INDEX IF NOT EXISTS ix_topology_device_icons_type_name ON topology_device_icons USING btree (device_type, name, created_at, id);
CREATE INDEX IF NOT EXISTS idx_topology_run_devices_device_id ON topology_discovery_run_devices USING btree (device_id);
CREATE INDEX IF NOT EXISTS idx_topology_run_devices_run_id ON topology_discovery_run_devices USING btree (run_id);
CREATE INDEX IF NOT EXISTS idx_topology_run_devices_status ON topology_discovery_run_devices USING btree (run_id, status);
CREATE UNIQUE INDEX IF NOT EXISTS uq_topology_run_device ON topology_discovery_run_devices USING btree (run_id, device_id);
CREATE INDEX IF NOT EXISTS idx_topology_runs_lease ON topology_discovery_runs USING btree (status, lease_expires_at);
CREATE INDEX IF NOT EXISTS idx_topology_runs_site_status ON topology_discovery_runs USING btree (site_id, status);
CREATE INDEX IF NOT EXISTS idx_topology_runs_started_at ON topology_discovery_runs USING btree (started_at);
CREATE INDEX IF NOT EXISTS idx_topology_runs_status ON topology_discovery_runs USING btree (status);
CREATE UNIQUE INDEX IF NOT EXISTS uq_topology_runs_idempotency ON topology_discovery_runs USING btree (idempotency_key) WHERE (idempotency_key <> ''::text);
CREATE INDEX IF NOT EXISTS ix_topology_edge_evidence_edge ON topology_edge_evidence USING btree (edge_id, observed_at);
CREATE INDEX IF NOT EXISTS ix_topology_edge_history_edge ON topology_edge_history USING btree (tenant_id, edge_id, created_at);
CREATE INDEX IF NOT EXISTS ix_topology_edges_tenant_status ON topology_edges USING btree (tenant_id, status, relation_type);
CREATE INDEX IF NOT EXISTS ix_topology_group_members_group ON topology_group_members USING btree (group_id, status);
CREATE INDEX IF NOT EXISTS ix_topology_history_entity ON topology_history USING btree (tenant_id, entity_type, entity_id, created_at);
CREATE INDEX IF NOT EXISTS ix_topology_history_event ON topology_history USING btree (tenant_id, event_type, created_at);
CREATE INDEX IF NOT EXISTS idx_topology_layouts_updated_at ON topology_layouts USING btree (updated_at);
CREATE UNIQUE INDEX IF NOT EXISTS idx_topo_links_key ON topology_links USING btree (link_key);
CREATE INDEX IF NOT EXISTS idx_topo_links_source_target ON topology_links USING btree (source_device_id, target_device_id);
CREATE INDEX IF NOT EXISTS idx_topo_links_src_intf ON topology_links USING btree (source_interface_id);
CREATE INDEX IF NOT EXISTS idx_topo_links_target_device_id ON topology_links USING btree (target_device_id);
CREATE INDEX IF NOT EXISTS idx_topo_links_tgt_intf ON topology_links USING btree (target_interface_id);
CREATE INDEX IF NOT EXISTS idx_topology_links_kind ON topology_links USING btree (link_kind);
CREATE INDEX IF NOT EXISTS idx_topology_links_sites ON topology_links USING btree (source_site_id, target_site_id);
CREATE INDEX IF NOT EXISTS idx_topology_links_status_last_seen ON topology_links USING btree (status, last_seen);
CREATE INDEX IF NOT EXISTS ix_topology_nodes_tenant_type ON topology_nodes USING btree (tenant_id, node_type, status);
CREATE INDEX IF NOT EXISTS idx_topology_obs_collected_at ON topology_observations USING btree (collected_at);
CREATE INDEX IF NOT EXISTS idx_topology_obs_match_status ON topology_observations USING btree (match_status, source_site_id);
CREATE INDEX IF NOT EXISTS idx_topology_obs_target ON topology_observations USING btree (target_device_id);
CREATE INDEX IF NOT EXISTS idx_topology_obs_target_source ON topology_observations USING btree (target_device_id, source_device_id);
CREATE UNIQUE INDEX IF NOT EXISTS idx_topology_obs_unique ON topology_observations USING btree (source_device_id, source_port_normalized, neighbor_name_normalized, target_device_id, target_port_normalized, protocol);
CREATE INDEX IF NOT EXISTS idx_topology_observations_active ON topology_observations USING btree (source_device_id, is_active, last_seen_at);
CREATE INDEX IF NOT EXISTS idx_topology_observations_run_collected ON topology_observations USING btree (discovery_run_id, collected_at);
CREATE INDEX IF NOT EXISTS ix_topology_protocol_obs_protocol ON topology_protocol_observations USING btree (protocol, relation_type, last_seen);
CREATE INDEX IF NOT EXISTS ix_topology_protocol_obs_source ON topology_protocol_observations USING btree (source_device_id, is_active, last_seen);
CREATE INDEX IF NOT EXISTS ix_topology_protocol_obs_target ON topology_protocol_observations USING btree (target_device_id, protocol, is_active);
CREATE INDEX IF NOT EXISTS ix_topology_relations_type ON topology_relations USING btree (tenant_id, relation_type, status);
CREATE UNIQUE INDEX IF NOT EXISTS uq_user_resource_scope ON user_resource_scopes USING btree (user_id, resource_type, scope_type, scope_id);
CREATE INDEX IF NOT EXISTS idx_vlan_business_lookup ON vlan_business_bindings USING btree (site_id, vrf_id, vlan_id, status);
CREATE UNIQUE INDEX IF NOT EXISTS uq_vlan_business_scope ON vlan_business_bindings USING btree (site_id, vrf_id, vlan_id, business_system);
CREATE INDEX IF NOT EXISTS idx_vlans_discovery_freshness ON vlans USING btree (last_discovered_at, discovery_source);
CREATE INDEX IF NOT EXISTS idx_vlans_site_vlan ON vlans USING btree (site_id, vlan_id);
CREATE INDEX IF NOT EXISTS idx_vlans_tenant ON vlans USING btree (tenant_id);
CREATE UNIQUE INDEX IF NOT EXISTS uq_vlans_group_vid ON vlans USING btree (vlan_group_id, vlan_id) WHERE (vlan_group_id IS NOT NULL);
CREATE UNIQUE INDEX IF NOT EXISTS uq_vlans_site_vlan ON vlans USING btree (site_id, vlan_id);
CREATE INDEX IF NOT EXISTS idx_vrfs_tenant ON vrfs USING btree (tenant_id);
CREATE UNIQUE INDEX IF NOT EXISTS uq_vrfs_tenant_name ON vrfs USING btree (tenant_id, vrf_name);
CREATE INDEX IF NOT EXISTS idx_wan_alert_audit_event ON wan_alert_event_audit USING btree (event_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_wan_events_direction ON wan_alert_events USING btree (link_id, direction, started_at DESC);
CREATE INDEX IF NOT EXISTS idx_wan_events_link_time ON wan_alert_events USING btree (link_id, started_at DESC);
CREATE INDEX IF NOT EXISTS idx_wan_events_status_time ON wan_alert_events USING btree (status, started_at DESC);
CREATE UNIQUE INDEX IF NOT EXISTS uq_wan_active_alert ON wan_alert_events USING btree (link_id, metric) WHERE (status = ANY (ARRAY['firing'::text, 'acknowledged'::text]));
CREATE INDEX IF NOT EXISTS idx_wan_baselines_link_time ON wan_baselines USING btree (link_id, weekday, hour);
CREATE INDEX IF NOT EXISTS idx_wan_capacity_link_period ON wan_capacity_recommendations USING btree (link_id, period_end DESC);
CREATE INDEX IF NOT EXISTS idx_wan_correlation_time ON wan_correlation_events USING btree (status, starts_at DESC);
CREATE UNIQUE INDEX IF NOT EXISTS uq_wan_active_correlation ON wan_correlation_events USING btree (correlation_group, root_cause_code) WHERE (status = ANY (ARRAY['open'::text, 'acknowledged'::text]));
CREATE INDEX IF NOT EXISTS idx_wan_correlation_evidence_event ON wan_correlation_evidence USING btree (event_id, observed_at);
CREATE INDEX IF NOT EXISTS idx_wan_endpoint_samples_binding_time_m0361 ON wan_endpoint_samples USING btree (link_id, side, endpoint_id, measurement_binding_version, sampled_at DESC);
CREATE INDEX IF NOT EXISTS idx_wan_endpoint_samples_scope_time_m0361 ON wan_endpoint_samples USING btree (tenant_id, link_id, side, sampled_at DESC);
CREATE INDEX IF NOT EXISTS idx_wan_line_probe_samples_context_time ON wan_line_probe_samples USING btree (context_id, scheduled_at DESC);
CREATE INDEX IF NOT EXISTS idx_wan_line_probe_samples_link_purpose_time ON wan_line_probe_samples USING btree (link_id, purpose, scheduled_at DESC);
CREATE INDEX IF NOT EXISTS idx_wan_line_probe_samples_target_time ON wan_line_probe_samples USING btree (tenant_id, target_id, scheduled_at DESC);
CREATE INDEX IF NOT EXISTS idx_wan_line_probe_samples_tenant_link_time ON wan_line_probe_samples USING btree (tenant_id, link_id, scheduled_at DESC);
CREATE INDEX IF NOT EXISTS idx_wan_line_quality_slots_tenant_link_time ON wan_line_quality_slots USING btree (tenant_id, link_id, slot_start DESC);
CREATE INDEX IF NOT EXISTS idx_wan_line_sla_snapshots_tenant_link_time ON wan_line_sla_snapshots USING btree (tenant_id, link_id, window_end DESC);
CREATE INDEX IF NOT EXISTS idx_wan_link_contract_history_link ON wan_link_contract_history USING btree (link_id, configuration_version DESC);
CREATE INDEX IF NOT EXISTS idx_wan_link_contract_history_tenant ON wan_link_contract_history USING btree (tenant_id, effective_at DESC);
CREATE INDEX IF NOT EXISTS idx_wan_endpoint_history_tenant_link_time ON wan_link_endpoint_history USING btree (tenant_id, link_id, valid_from DESC);
CREATE INDEX IF NOT EXISTS idx_wan_link_endpoints_link ON wan_link_endpoints USING btree (link_id, side);
CREATE INDEX IF NOT EXISTS idx_wan_link_endpoints_tenant_site ON wan_link_endpoints USING btree (tenant_id, site_id);
CREATE INDEX IF NOT EXISTS idx_wan_group_members_link ON wan_link_group_members USING btree (link_id);
CREATE INDEX IF NOT EXISTS idx_wan_link_samples_1h_link_time ON wan_link_samples_1h USING btree (link_id, bucket_start DESC);
CREATE INDEX IF NOT EXISTS idx_wan_link_samples_1h_time ON wan_link_samples_1h USING btree (bucket_start DESC);
CREATE INDEX IF NOT EXISTS idx_wan_samples_link_time ON wan_link_samples_1m USING btree (link_id, sampled_at DESC);
CREATE INDEX IF NOT EXISTS idx_wan_samples_quality ON wan_link_samples_1m USING btree (link_id, collection_status, sampled_at DESC);
CREATE INDEX IF NOT EXISTS idx_wan_samples_time ON wan_link_samples_1m USING btree (sampled_at DESC);
CREATE INDEX IF NOT EXISTS brin_wan_samples_1m_partitioned_time ON wan_link_samples_1m_partitioned USING brin (sampled_at);
CREATE INDEX IF NOT EXISTS idx_wan_samples_1m_part_link_time ON wan_link_samples_1m_partitioned USING btree (link_id, sampled_at DESC);
CREATE INDEX IF NOT EXISTS idx_wan_link_samples_5m_link_time ON wan_link_samples_5m USING btree (link_id, bucket_start DESC);
CREATE INDEX IF NOT EXISTS idx_wan_link_samples_5m_time ON wan_link_samples_5m USING btree (bucket_start DESC);
CREATE INDEX IF NOT EXISTS idx_wan_link_samples_daily_link_time ON wan_link_samples_daily USING btree (link_id, bucket_start DESC);
CREATE INDEX IF NOT EXISTS idx_wan_link_samples_daily_time ON wan_link_samples_daily USING btree (bucket_start DESC);
CREATE INDEX IF NOT EXISTS idx_wan_link_sla_policy_history_link ON wan_link_sla_policy_history USING btree (link_id, policy_version DESC);
CREATE INDEX IF NOT EXISTS idx_wan_links_device ON wan_links USING btree (device_id);
CREATE INDEX IF NOT EXISTS idx_wan_links_site ON wan_links USING btree (site_id, enabled);
CREATE INDEX IF NOT EXISTS idx_wan_links_tenant_service_type_m0360 ON wan_links USING btree (tenant_id, service_type, site_id);
CREATE INDEX IF NOT EXISTS idx_wan_links_tenant_site ON wan_links USING btree (tenant_id, site_id, updated_at DESC);
CREATE UNIQUE INDEX IF NOT EXISTS uq_wan_links_interface ON wan_links USING btree (device_id, interface_id);
CREATE INDEX IF NOT EXISTS idx_wan_maintenance_window ON wan_maintenance_windows USING btree (starts_at, ends_at, enabled);
CREATE INDEX IF NOT EXISTS idx_wan_probe_binding_audit ON wan_probe_binding_audit USING btree (binding_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_wan_probe_bindings_executor_m0362 ON wan_probe_bindings USING btree (executor_type, executor_id, enabled);
CREATE INDEX IF NOT EXISTS idx_wan_probe_bindings_purpose ON wan_probe_bindings USING btree (purpose, enabled);
CREATE INDEX IF NOT EXISTS idx_wan_probe_bindings_target ON wan_probe_bindings USING btree (target_id, enabled);
CREATE UNIQUE INDEX IF NOT EXISTS uq_wan_probe_bindings_link_target_purpose ON wan_probe_bindings USING btree (link_id, target_id, purpose);
CREATE INDEX IF NOT EXISTS idx_wan_reports_period ON wan_report_runs USING btree (report_type, period_end DESC);
CREATE INDEX IF NOT EXISTS idx_wan_retention_runs_time ON wan_retention_runs USING btree (started_at DESC);
CREATE INDEX IF NOT EXISTS idx_wan_service_members_circuit_m0363 ON wan_service_circuit_members USING btree (tenant_id, circuit_id);
CREATE INDEX IF NOT EXISTS idx_wan_service_configuration_history_m0363 ON wan_service_configuration_history USING btree (tenant_id, service_id, configuration_version DESC);
CREATE INDEX IF NOT EXISTS idx_wan_service_endpoints_tenant_site_m0363 ON wan_service_endpoints USING btree (tenant_id, site_id, service_id);
CREATE INDEX IF NOT EXISTS idx_wan_service_evidence_latest_m0363 ON wan_service_path_evidence USING btree (tenant_id, service_id, observed_at DESC);
CREATE INDEX IF NOT EXISTS idx_wan_services_tenant_status_m0363 ON wan_services USING btree (tenant_id, status, updated_at DESC);

CREATE INDEX IF NOT EXISTS brin_wan_samples_1m_partitioned_time ON wan_link_samples_1m_partitioned USING brin (sampled_at);
CREATE INDEX IF NOT EXISTS idx_wan_samples_1m_part_link_time ON wan_link_samples_1m_partitioned USING btree (link_id, sampled_at DESC);
CREATE UNIQUE INDEX IF NOT EXISTS uq_devices_id_asset_id ON devices USING btree (id, asset_id);
CREATE UNIQUE INDEX IF NOT EXISTS uq_devices_id_tenant_id ON devices USING btree (id, tenant_id);
CREATE UNIQUE INDEX IF NOT EXISTS uq_interfaces_device_id_m0363 ON interfaces USING btree (device_id, id, if_index);
CREATE UNIQUE INDEX IF NOT EXISTS uq_ipam_address_spaces_id_tenant ON ipam_address_spaces USING btree (id, security_tenant_id);
CREATE UNIQUE INDEX IF NOT EXISTS uq_sites_tenant_id_m0363 ON sites USING btree (tenant_id, id);
CREATE UNIQUE INDEX IF NOT EXISTS uq_vrfs_id_tenant_id ON vrfs USING btree (id, tenant_id);
CREATE UNIQUE INDEX IF NOT EXISTS uq_wan_links_tenant_id_m0363 ON wan_links USING btree (tenant_id, id);
-- === 4. FOREIGN KEY CONSTRAINTS ===
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'ai_agent_run' AND c.conname = 'ai_agent_run_agent_id_fkey') THEN ALTER TABLE ai_agent_run ADD CONSTRAINT ai_agent_run_agent_id_fkey FOREIGN KEY (agent_id) REFERENCES ai_agent(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'ai_agent_step' AND c.conname = 'ai_agent_step_run_id_fkey') THEN ALTER TABLE ai_agent_step ADD CONSTRAINT ai_agent_step_run_id_fkey FOREIGN KEY (run_id) REFERENCES ai_agent_run(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'ai_document' AND c.conname = 'ai_document_knowledge_base_id_fkey') THEN ALTER TABLE ai_document ADD CONSTRAINT ai_document_knowledge_base_id_fkey FOREIGN KEY (knowledge_base_id) REFERENCES ai_knowledge_base(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'ai_document_chunk' AND c.conname = 'ai_document_chunk_document_id_fkey') THEN ALTER TABLE ai_document_chunk ADD CONSTRAINT ai_document_chunk_document_id_fkey FOREIGN KEY (document_id) REFERENCES ai_document(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'ai_document_revision' AND c.conname = 'ai_document_revision_document_id_fkey') THEN ALTER TABLE ai_document_revision ADD CONSTRAINT ai_document_revision_document_id_fkey FOREIGN KEY (document_id) REFERENCES ai_document(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'ai_experiment_case_result' AND c.conname = 'ai_experiment_case_result_experiment_run_id_fkey') THEN ALTER TABLE ai_experiment_case_result ADD CONSTRAINT ai_experiment_case_result_experiment_run_id_fkey FOREIGN KEY (experiment_run_id) REFERENCES ai_experiment_run(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'ai_knowledge_directory' AND c.conname = 'ai_knowledge_directory_knowledge_base_id_fkey') THEN ALTER TABLE ai_knowledge_directory ADD CONSTRAINT ai_knowledge_directory_knowledge_base_id_fkey FOREIGN KEY (knowledge_base_id) REFERENCES ai_knowledge_base(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'ai_knowledge_directory' AND c.conname = 'ai_knowledge_directory_parent_id_fkey') THEN ALTER TABLE ai_knowledge_directory ADD CONSTRAINT ai_knowledge_directory_parent_id_fkey FOREIGN KEY (parent_id) REFERENCES ai_knowledge_directory(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'ai_knowledge_directory_state' AND c.conname = 'ai_knowledge_directory_state_knowledge_base_id_fkey') THEN ALTER TABLE ai_knowledge_directory_state ADD CONSTRAINT ai_knowledge_directory_state_knowledge_base_id_fkey FOREIGN KEY (knowledge_base_id) REFERENCES ai_knowledge_base(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'ai_messages' AND c.conname = 'ai_messages_conversation_id_fkey') THEN ALTER TABLE ai_messages ADD CONSTRAINT ai_messages_conversation_id_fkey FOREIGN KEY (conversation_id) REFERENCES ai_conversations(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'ai_model' AND c.conname = 'ai_model_provider_id_fkey') THEN ALTER TABLE ai_model ADD CONSTRAINT ai_model_provider_id_fkey FOREIGN KEY (provider_id) REFERENCES ai_provider(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'ai_model_acl' AND c.conname = 'ai_model_acl_model_id_fkey') THEN ALTER TABLE ai_model_acl ADD CONSTRAINT ai_model_acl_model_id_fkey FOREIGN KEY (model_id) REFERENCES ai_model(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'ai_model_health_check' AND c.conname = 'ai_model_health_check_model_id_fkey') THEN ALTER TABLE ai_model_health_check ADD CONSTRAINT ai_model_health_check_model_id_fkey FOREIGN KEY (model_id) REFERENCES ai_model(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'ai_model_route' AND c.conname = 'ai_model_route_model_id_fkey') THEN ALTER TABLE ai_model_route ADD CONSTRAINT ai_model_route_model_id_fkey FOREIGN KEY (model_id) REFERENCES ai_model(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'ai_prompt_version' AND c.conname = 'ai_prompt_version_prompt_id_fkey') THEN ALTER TABLE ai_prompt_version ADD CONSTRAINT ai_prompt_version_prompt_id_fkey FOREIGN KEY (prompt_id) REFERENCES ai_prompt(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'ai_provider_key_audit' AND c.conname = 'ai_provider_key_audit_provider_id_fkey') THEN ALTER TABLE ai_provider_key_audit ADD CONSTRAINT ai_provider_key_audit_provider_id_fkey FOREIGN KEY (provider_id) REFERENCES ai_provider(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'ai_provider_key_rotation' AND c.conname = 'ai_provider_key_rotation_provider_id_fkey') THEN ALTER TABLE ai_provider_key_rotation ADD CONSTRAINT ai_provider_key_rotation_provider_id_fkey FOREIGN KEY (provider_id) REFERENCES ai_provider(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'ai_shadow_observation' AND c.conname = 'ai_shadow_observation_experiment_run_id_fkey') THEN ALTER TABLE ai_shadow_observation ADD CONSTRAINT ai_shadow_observation_experiment_run_id_fkey FOREIGN KEY (experiment_run_id) REFERENCES ai_experiment_run(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'ai_user_model_preference' AND c.conname = 'ai_user_model_preference_model_id_fkey') THEN ALTER TABLE ai_user_model_preference ADD CONSTRAINT ai_user_model_preference_model_id_fkey FOREIGN KEY (model_id) REFERENCES ai_model(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'alarms' AND c.conname = 'alarms_device_id_fkey') THEN ALTER TABLE alarms ADD CONSTRAINT alarms_device_id_fkey FOREIGN KEY (device_id) REFERENCES devices(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'alert_activity' AND c.conname = 'alert_activity_alert_id_fkey') THEN ALTER TABLE alert_activity ADD CONSTRAINT alert_activity_alert_id_fkey FOREIGN KEY (alert_id) REFERENCES alert_events(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'alert_correlations' AND c.conname = 'alert_correlations_alert_id_fkey') THEN ALTER TABLE alert_correlations ADD CONSTRAINT alert_correlations_alert_id_fkey FOREIGN KEY (alert_id) REFERENCES alert_events(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'alert_rule_history' AND c.conname = 'alert_rule_history_rule_id_fkey') THEN ALTER TABLE alert_rule_history ADD CONSTRAINT alert_rule_history_rule_id_fkey FOREIGN KEY (rule_id) REFERENCES alert_rules(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'alert_rule_history' AND c.conname = 'alert_rule_history_settings_id_fkey') THEN ALTER TABLE alert_rule_history ADD CONSTRAINT alert_rule_history_settings_id_fkey FOREIGN KEY (settings_id) REFERENCES alert_rule_settings(id); END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'arp_table' AND c.conname = 'arp_table_device_id_fkey') THEN ALTER TABLE arp_table ADD CONSTRAINT arp_table_device_id_fkey FOREIGN KEY (device_id) REFERENCES devices(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'asset_chassis_members' AND c.conname = 'asset_chassis_members_asset_id_fkey') THEN ALTER TABLE asset_chassis_members ADD CONSTRAINT asset_chassis_members_asset_id_fkey FOREIGN KEY (asset_id) REFERENCES physical_assets(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'asset_remote_desktop_profiles' AND c.conname = 'asset_remote_desktop_profiles_admin_credential_fkey') THEN ALTER TABLE asset_remote_desktop_profiles ADD CONSTRAINT asset_remote_desktop_profiles_admin_credential_fkey FOREIGN KEY (admin_credential_id) REFERENCES credentials(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'asset_remote_desktop_profiles' AND c.conname = 'asset_remote_desktop_profiles_asset_fkey') THEN ALTER TABLE asset_remote_desktop_profiles ADD CONSTRAINT asset_remote_desktop_profiles_asset_fkey FOREIGN KEY (asset_id) REFERENCES physical_assets(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'asset_remote_desktop_profiles' AND c.conname = 'asset_remote_desktop_profiles_normal_credential_fkey') THEN ALTER TABLE asset_remote_desktop_profiles ADD CONSTRAINT asset_remote_desktop_profiles_normal_credential_fkey FOREIGN KEY (normal_credential_id) REFERENCES credentials(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'asset_ssh_access_profiles' AND c.conname = 'asset_ssh_access_profiles_asset_fkey') THEN ALTER TABLE asset_ssh_access_profiles ADD CONSTRAINT asset_ssh_access_profiles_asset_fkey FOREIGN KEY (asset_id) REFERENCES physical_assets(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'asset_stack_members' AND c.conname = 'asset_stack_members_asset_id_fkey') THEN ALTER TABLE asset_stack_members ADD CONSTRAINT asset_stack_members_asset_id_fkey FOREIGN KEY (asset_id) REFERENCES physical_assets(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'asset_stack_members' AND c.conname = 'asset_stack_members_rack_id_fkey') THEN ALTER TABLE asset_stack_members ADD CONSTRAINT asset_stack_members_rack_id_fkey FOREIGN KEY (rack_id) REFERENCES racks(id) ON DELETE SET NULL; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'asset_stack_members' AND c.conname = 'asset_stack_members_replaced_by_id_fkey') THEN ALTER TABLE asset_stack_members ADD CONSTRAINT asset_stack_members_replaced_by_id_fkey FOREIGN KEY (replaced_by_id) REFERENCES asset_stack_members(id) ON DELETE SET NULL; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'asset_web_access_profiles' AND c.conname = 'asset_web_access_profiles_asset_id_fkey') THEN ALTER TABLE asset_web_access_profiles ADD CONSTRAINT asset_web_access_profiles_asset_id_fkey FOREIGN KEY (asset_id) REFERENCES physical_assets(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'bgp_route_table' AND c.conname = 'bgp_route_table_device_id_fkey') THEN ALTER TABLE bgp_route_table ADD CONSTRAINT bgp_route_table_device_id_fkey FOREIGN KEY (device_id) REFERENCES devices(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'capacity_snapshots' AND c.conname = 'capacity_snapshots_device_id_fkey') THEN ALTER TABLE capacity_snapshots ADD CONSTRAINT capacity_snapshots_device_id_fkey FOREIGN KEY (device_id) REFERENCES devices(id); END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'change_order_control_sheet_attachments' AND c.conname = 'change_order_control_sheet_attachments_order_id_fkey') THEN ALTER TABLE change_order_control_sheet_attachments ADD CONSTRAINT change_order_control_sheet_attachments_order_id_fkey FOREIGN KEY (order_id) REFERENCES change_orders(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'cmdb_collection_snapshots' AND c.conname = 'cmdb_collection_snapshots_device_id_fkey') THEN ALTER TABLE cmdb_collection_snapshots ADD CONSTRAINT cmdb_collection_snapshots_device_id_fkey FOREIGN KEY (device_id) REFERENCES devices(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'cmdb_device_interface_address_observations' AND c.conname = 'cmdb_device_interface_address_observations_device_id_fkey') THEN ALTER TABLE cmdb_device_interface_address_observations ADD CONSTRAINT cmdb_device_interface_address_observations_device_id_fkey FOREIGN KEY (device_id) REFERENCES devices(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'cmdb_device_interface_observations' AND c.conname = 'cmdb_device_interface_observations_device_id_fkey') THEN ALTER TABLE cmdb_device_interface_observations ADD CONSTRAINT cmdb_device_interface_observations_device_id_fkey FOREIGN KEY (device_id) REFERENCES devices(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'cmdb_device_vlan_observations' AND c.conname = 'cmdb_device_vlan_observations_device_id_fkey') THEN ALTER TABLE cmdb_device_vlan_observations ADD CONSTRAINT cmdb_device_vlan_observations_device_id_fkey FOREIGN KEY (device_id) REFERENCES devices(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'cmdb_device_vlan_port_observations' AND c.conname = 'cmdb_device_vlan_port_observations_device_id_vlan_id_fkey') THEN ALTER TABLE cmdb_device_vlan_port_observations ADD CONSTRAINT cmdb_device_vlan_port_observations_device_id_vlan_id_fkey FOREIGN KEY (device_id, vlan_id) REFERENCES cmdb_device_vlan_observations(device_id, vlan_id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'collector_task_queue' AND c.conname = 'collector_task_queue_device_id_fkey') THEN ALTER TABLE collector_task_queue ADD CONSTRAINT collector_task_queue_device_id_fkey FOREIGN KEY (device_id) REFERENCES devices(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'compliance_findings' AND c.conname = 'compliance_findings_device_id_fkey') THEN ALTER TABLE compliance_findings ADD CONSTRAINT compliance_findings_device_id_fkey FOREIGN KEY (device_id) REFERENCES devices(id); END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'compliance_findings' AND c.conname = 'compliance_findings_rule_id_fkey') THEN ALTER TABLE compliance_findings ADD CONSTRAINT compliance_findings_rule_id_fkey FOREIGN KEY (rule_id) REFERENCES compliance_rules(id); END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'compliance_findings' AND c.conname = 'compliance_findings_run_id_fkey') THEN ALTER TABLE compliance_findings ADD CONSTRAINT compliance_findings_run_id_fkey FOREIGN KEY (run_id) REFERENCES compliance_runs(id); END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'config_backup_run_devices' AND c.conname = 'config_backup_run_devices_device_id_fkey') THEN ALTER TABLE config_backup_run_devices ADD CONSTRAINT config_backup_run_devices_device_id_fkey FOREIGN KEY (device_id) REFERENCES devices(id) ON DELETE SET NULL; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'config_backup_run_devices' AND c.conname = 'config_backup_run_devices_run_id_fkey') THEN ALTER TABLE config_backup_run_devices ADD CONSTRAINT config_backup_run_devices_run_id_fkey FOREIGN KEY (run_id) REFERENCES config_backup_runs(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'config_backups' AND c.conname = 'config_backups_device_id_fkey') THEN ALTER TABLE config_backups ADD CONSTRAINT config_backups_device_id_fkey FOREIGN KEY (device_id) REFERENCES devices(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'config_drift_results' AND c.conname = 'config_drift_results_device_id_fkey') THEN ALTER TABLE config_drift_results ADD CONSTRAINT config_drift_results_device_id_fkey FOREIGN KEY (device_id) REFERENCES devices(id); END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'config_snapshots' AND c.conname = 'config_snapshots_device_id_fkey') THEN ALTER TABLE config_snapshots ADD CONSTRAINT config_snapshots_device_id_fkey FOREIGN KEY (device_id) REFERENCES devices(id); END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'config_snapshots' AND c.conname = 'config_snapshots_storage_config_id_fkey') THEN ALTER TABLE config_snapshots ADD CONSTRAINT config_snapshots_storage_config_id_fkey FOREIGN KEY (storage_config_id) REFERENCES storage_provider_configs(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'credential_password_sync_jobs' AND c.conname = 'credential_password_sync_jobs_job_id_fkey') THEN ALTER TABLE credential_password_sync_jobs ADD CONSTRAINT credential_password_sync_jobs_job_id_fkey FOREIGN KEY (job_id) REFERENCES jobs(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'credential_password_sync_targets' AND c.conname = 'credential_password_sync_targets_job_id_fkey') THEN ALTER TABLE credential_password_sync_targets ADD CONSTRAINT credential_password_sync_targets_job_id_fkey FOREIGN KEY (job_id) REFERENCES credential_password_sync_jobs(job_id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'credential_password_sync_targets' AND c.conname = 'credential_password_sync_targets_job_target_id_fkey') THEN ALTER TABLE credential_password_sync_targets ADD CONSTRAINT credential_password_sync_targets_job_target_id_fkey FOREIGN KEY (job_target_id) REFERENCES job_targets(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'device_collection_status' AND c.conname = 'device_collection_status_device_id_fkey') THEN ALTER TABLE device_collection_status ADD CONSTRAINT device_collection_status_device_id_fkey FOREIGN KEY (device_id) REFERENCES devices(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'device_health_samples' AND c.conname = 'device_health_samples_device_id_fkey') THEN ALTER TABLE device_health_samples ADD CONSTRAINT device_health_samples_device_id_fkey FOREIGN KEY (device_id) REFERENCES devices(id); END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'device_telemetry_hourly' AND c.conname = 'device_telemetry_hourly_device_id_fkey') THEN ALTER TABLE device_telemetry_hourly ADD CONSTRAINT device_telemetry_hourly_device_id_fkey FOREIGN KEY (device_id) REFERENCES devices(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'device_telemetry_samples' AND c.conname = 'device_telemetry_samples_device_id_fkey') THEN ALTER TABLE device_telemetry_samples ADD CONSTRAINT device_telemetry_samples_device_id_fkey FOREIGN KEY (device_id) REFERENCES devices(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'devices' AND c.conname = 'fk_devices_platform_profile') THEN ALTER TABLE devices ADD CONSTRAINT fk_devices_platform_profile FOREIGN KEY (platform_profile_id) REFERENCES platform_profiles(id) ON DELETE SET NULL NOT VALID; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'discovery_observations' AND c.conname = 'discovery_observations_run_id_fkey') THEN ALTER TABLE discovery_observations ADD CONSTRAINT discovery_observations_run_id_fkey FOREIGN KEY (run_id) REFERENCES discovery_runs(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'discovery_observations' AND c.conname = 'discovery_observations_source_device_id_fkey') THEN ALTER TABLE discovery_observations ADD CONSTRAINT discovery_observations_source_device_id_fkey FOREIGN KEY (source_device_id) REFERENCES devices(id) ON DELETE SET NULL; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'execution_device_results' AND c.conname = 'execution_device_results_execution_id_fkey') THEN ALTER TABLE execution_device_results ADD CONSTRAINT execution_device_results_execution_id_fkey FOREIGN KEY (execution_id) REFERENCES playbook_executions(id); END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'fiber_cables' AND c.conname = 'fiber_cables_a_location_id_fkey') THEN ALTER TABLE fiber_cables ADD CONSTRAINT fiber_cables_a_location_id_fkey FOREIGN KEY (a_location_id) REFERENCES locations(id) ON DELETE SET NULL; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'fiber_cables' AND c.conname = 'fiber_cables_site_id_fkey') THEN ALTER TABLE fiber_cables ADD CONSTRAINT fiber_cables_site_id_fkey FOREIGN KEY (site_id) REFERENCES sites(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'fiber_cables' AND c.conname = 'fiber_cables_z_location_id_fkey') THEN ALTER TABLE fiber_cables ADD CONSTRAINT fiber_cables_z_location_id_fkey FOREIGN KEY (z_location_id) REFERENCES locations(id) ON DELETE SET NULL; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'fiber_circuits' AND c.conname = 'fiber_circuits_endpoint_a_id_fkey') THEN ALTER TABLE fiber_circuits ADD CONSTRAINT fiber_circuits_endpoint_a_id_fkey FOREIGN KEY (endpoint_a_id) REFERENCES fiber_endpoints(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'fiber_circuits' AND c.conname = 'fiber_circuits_endpoint_z_id_fkey') THEN ALTER TABLE fiber_circuits ADD CONSTRAINT fiber_circuits_endpoint_z_id_fkey FOREIGN KEY (endpoint_z_id) REFERENCES fiber_endpoints(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'fiber_circuits' AND c.conname = 'fiber_circuits_site_id_fkey') THEN ALTER TABLE fiber_circuits ADD CONSTRAINT fiber_circuits_site_id_fkey FOREIGN KEY (site_id) REFERENCES sites(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'fiber_connections' AND c.conname = 'fiber_connections_dst_endpoint_id_fkey') THEN ALTER TABLE fiber_connections ADD CONSTRAINT fiber_connections_dst_endpoint_id_fkey FOREIGN KEY (dst_endpoint_id) REFERENCES fiber_endpoints(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'fiber_connections' AND c.conname = 'fiber_connections_site_id_fkey') THEN ALTER TABLE fiber_connections ADD CONSTRAINT fiber_connections_site_id_fkey FOREIGN KEY (site_id) REFERENCES sites(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'fiber_connections' AND c.conname = 'fiber_connections_src_endpoint_id_fkey') THEN ALTER TABLE fiber_connections ADD CONSTRAINT fiber_connections_src_endpoint_id_fkey FOREIGN KEY (src_endpoint_id) REFERENCES fiber_endpoints(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'fiber_cores' AND c.conname = 'fiber_cores_cable_id_fkey') THEN ALTER TABLE fiber_cores ADD CONSTRAINT fiber_cores_cable_id_fkey FOREIGN KEY (cable_id) REFERENCES fiber_cables(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'fiber_enclosures' AND c.conname = 'fiber_enclosures_location_id_fkey') THEN ALTER TABLE fiber_enclosures ADD CONSTRAINT fiber_enclosures_location_id_fkey FOREIGN KEY (location_id) REFERENCES locations(id) ON DELETE SET NULL; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'fiber_enclosures' AND c.conname = 'fiber_enclosures_rack_id_fkey') THEN ALTER TABLE fiber_enclosures ADD CONSTRAINT fiber_enclosures_rack_id_fkey FOREIGN KEY (rack_id) REFERENCES racks(id) ON DELETE SET NULL; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'fiber_enclosures' AND c.conname = 'fiber_enclosures_site_id_fkey') THEN ALTER TABLE fiber_enclosures ADD CONSTRAINT fiber_enclosures_site_id_fkey FOREIGN KEY (site_id) REFERENCES sites(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'fiber_endpoints' AND c.conname = 'fiber_endpoints_core_id_fkey') THEN ALTER TABLE fiber_endpoints ADD CONSTRAINT fiber_endpoints_core_id_fkey FOREIGN KEY (core_id) REFERENCES fiber_cores(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'fiber_endpoints' AND c.conname = 'fiber_endpoints_enclosure_id_fkey') THEN ALTER TABLE fiber_endpoints ADD CONSTRAINT fiber_endpoints_enclosure_id_fkey FOREIGN KEY (enclosure_id) REFERENCES fiber_enclosures(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'fiber_endpoints' AND c.conname = 'fiber_endpoints_site_id_fkey') THEN ALTER TABLE fiber_endpoints ADD CONSTRAINT fiber_endpoints_site_id_fkey FOREIGN KEY (site_id) REFERENCES sites(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'fiber_measurements' AND c.conname = 'fiber_measurements_site_id_fkey') THEN ALTER TABLE fiber_measurements ADD CONSTRAINT fiber_measurements_site_id_fkey FOREIGN KEY (site_id) REFERENCES sites(id) ON DELETE SET NULL; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'fiber_route_segments' AND c.conname = 'fiber_route_segments_cable_id_fkey') THEN ALTER TABLE fiber_route_segments ADD CONSTRAINT fiber_route_segments_cable_id_fkey FOREIGN KEY (cable_id) REFERENCES fiber_cables(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'fiber_route_segments' AND c.conname = 'fiber_route_segments_location_id_fkey') THEN ALTER TABLE fiber_route_segments ADD CONSTRAINT fiber_route_segments_location_id_fkey FOREIGN KEY (location_id) REFERENCES locations(id) ON DELETE SET NULL; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'incident_ticket_events' AND c.conname = 'incident_ticket_events_ticket_id_fkey') THEN ALTER TABLE incident_ticket_events ADD CONSTRAINT incident_ticket_events_ticket_id_fkey FOREIGN KEY (ticket_id) REFERENCES incident_tickets(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'incident_ticket_links' AND c.conname = 'incident_ticket_links_change_order_id_fkey') THEN ALTER TABLE incident_ticket_links ADD CONSTRAINT incident_ticket_links_change_order_id_fkey FOREIGN KEY (change_order_id) REFERENCES change_orders(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'incident_ticket_links' AND c.conname = 'incident_ticket_links_ticket_id_fkey') THEN ALTER TABLE incident_ticket_links ADD CONSTRAINT incident_ticket_links_ticket_id_fkey FOREIGN KEY (ticket_id) REFERENCES incident_tickets(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'incident_tickets' AND c.conname = 'incident_tickets_assigned_group_id_fkey') THEN ALTER TABLE incident_tickets ADD CONSTRAINT incident_tickets_assigned_group_id_fkey FOREIGN KEY (assigned_group_id) REFERENCES ticket_assignment_groups(id) ON DELETE SET NULL; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'incident_tickets' AND c.conname = 'incident_tickets_assignee_id_fkey') THEN ALTER TABLE incident_tickets ADD CONSTRAINT incident_tickets_assignee_id_fkey FOREIGN KEY (assignee_id) REFERENCES users(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'incident_tickets' AND c.conname = 'incident_tickets_merged_into_id_fkey') THEN ALTER TABLE incident_tickets ADD CONSTRAINT incident_tickets_merged_into_id_fkey FOREIGN KEY (merged_into_id) REFERENCES incident_tickets(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'incident_tickets' AND c.conname = 'incident_tickets_source_incident_id_fkey') THEN ALTER TABLE incident_tickets ADD CONSTRAINT incident_tickets_source_incident_id_fkey FOREIGN KEY (source_incident_id) REFERENCES monitoring_incidents(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'inspection_results' AND c.conname = 'inspection_results_device_id_fkey') THEN ALTER TABLE inspection_results ADD CONSTRAINT inspection_results_device_id_fkey FOREIGN KEY (device_id) REFERENCES devices(id); END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'inspection_results' AND c.conname = 'inspection_results_run_id_fkey') THEN ALTER TABLE inspection_results ADD CONSTRAINT inspection_results_run_id_fkey FOREIGN KEY (run_id) REFERENCES inspection_runs(id); END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'inspection_runs' AND c.conname = 'inspection_runs_schedule_id_fkey') THEN ALTER TABLE inspection_runs ADD CONSTRAINT inspection_runs_schedule_id_fkey FOREIGN KEY (schedule_id) REFERENCES inspection_schedules(id); END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'interfaces' AND c.conname = 'interfaces_device_id_fkey') THEN ALTER TABLE interfaces ADD CONSTRAINT interfaces_device_id_fkey FOREIGN KEY (device_id) REFERENCES devices(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'interfaces' AND c.conname = 'interfaces_parent_interface_id_fkey') THEN ALTER TABLE interfaces ADD CONSTRAINT interfaces_parent_interface_id_fkey FOREIGN KEY (parent_interface_id) REFERENCES interfaces(id) ON DELETE SET NULL; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'ip_addresses' AND c.conname = 'fk_ip_addresses_device') THEN ALTER TABLE ip_addresses ADD CONSTRAINT fk_ip_addresses_device FOREIGN KEY (device_id) REFERENCES devices(id) ON DELETE SET NULL NOT VALID; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'ip_addresses' AND c.conname = 'fk_ip_addresses_interface') THEN ALTER TABLE ip_addresses ADD CONSTRAINT fk_ip_addresses_interface FOREIGN KEY (interface_id) REFERENCES interfaces(id) ON DELETE SET NULL NOT VALID; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'ip_addresses' AND c.conname = 'fk_ip_addresses_pool') THEN ALTER TABLE ip_addresses ADD CONSTRAINT fk_ip_addresses_pool FOREIGN KEY (pool_id) REFERENCES ipam_pools(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'ip_addresses' AND c.conname = 'ip_addresses_address_space_id_fkey') THEN ALTER TABLE ip_addresses ADD CONSTRAINT ip_addresses_address_space_id_fkey FOREIGN KEY (address_space_id) REFERENCES ipam_address_spaces(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'ip_addresses' AND c.conname = 'ip_addresses_subnet_id_fkey') THEN ALTER TABLE ip_addresses ADD CONSTRAINT ip_addresses_subnet_id_fkey FOREIGN KEY (subnet_id) REFERENCES prefixes(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'ipam_address_spaces' AND c.conname = 'ipam_address_spaces_tenant_fk') THEN ALTER TABLE ipam_address_spaces ADD CONSTRAINT ipam_address_spaces_tenant_fk FOREIGN KEY (security_tenant_id) REFERENCES tenants(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'ipam_address_spaces' AND c.conname = 'ipam_address_spaces_vrf_tenant_fk') THEN ALTER TABLE ipam_address_spaces ADD CONSTRAINT ipam_address_spaces_vrf_tenant_fk FOREIGN KEY (vrf_id, security_tenant_id) REFERENCES vrfs(id, tenant_id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'ipam_aggregates' AND c.conname = 'ipam_aggregates_rir_id_fkey') THEN ALTER TABLE ipam_aggregates ADD CONSTRAINT ipam_aggregates_rir_id_fkey FOREIGN KEY (rir_id) REFERENCES ipam_rirs(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'ipam_asns' AND c.conname = 'ipam_asns_rir_id_fkey') THEN ALTER TABLE ipam_asns ADD CONSTRAINT ipam_asns_rir_id_fkey FOREIGN KEY (rir_id) REFERENCES ipam_rirs(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'ipam_asns' AND c.conname = 'ipam_asns_site_id_fkey') THEN ALTER TABLE ipam_asns ADD CONSTRAINT ipam_asns_site_id_fkey FOREIGN KEY (site_id) REFERENCES sites(id) ON DELETE SET NULL; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'ipam_current_endpoint_observations' AND c.conname = 'ipam_current_endpoint_observations_source_device_id_fkey') THEN ALTER TABLE ipam_current_endpoint_observations ADD CONSTRAINT ipam_current_endpoint_observations_source_device_id_fkey FOREIGN KEY (source_device_id) REFERENCES devices(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'ipam_current_fdb_observations' AND c.conname = 'ipam_current_fdb_observations_source_device_id_fkey') THEN ALTER TABLE ipam_current_fdb_observations ADD CONSTRAINT ipam_current_fdb_observations_source_device_id_fkey FOREIGN KEY (source_device_id) REFERENCES devices(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'ipam_current_fhrp_collection_states' AND c.conname = 'ipam_current_fhrp_collection_states_device_id_fkey') THEN ALTER TABLE ipam_current_fhrp_collection_states ADD CONSTRAINT ipam_current_fhrp_collection_states_device_id_fkey FOREIGN KEY (device_id) REFERENCES devices(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'ipam_current_fhrp_observations' AND c.conname = 'ipam_current_fhrp_observations_device_id_fkey') THEN ALTER TABLE ipam_current_fhrp_observations ADD CONSTRAINT ipam_current_fhrp_observations_device_id_fkey FOREIGN KEY (device_id) REFERENCES devices(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'ipam_device_routing_contexts' AND c.conname = 'ipam_device_routing_contexts_address_space_id_fkey') THEN ALTER TABLE ipam_device_routing_contexts ADD CONSTRAINT ipam_device_routing_contexts_address_space_id_fkey FOREIGN KEY (address_space_id) REFERENCES ipam_address_spaces(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'ipam_device_routing_contexts' AND c.conname = 'ipam_device_routing_contexts_device_id_fkey') THEN ALTER TABLE ipam_device_routing_contexts ADD CONSTRAINT ipam_device_routing_contexts_device_id_fkey FOREIGN KEY (device_id) REFERENCES devices(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'ipam_dhcp_leases' AND c.conname = 'fk_ipam_lease_address_space') THEN ALTER TABLE ipam_dhcp_leases ADD CONSTRAINT fk_ipam_lease_address_space FOREIGN KEY (address_space_id) REFERENCES ipam_address_spaces(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'ipam_dhcp_leases' AND c.conname = 'fk_ipam_lease_pool') THEN ALTER TABLE ipam_dhcp_leases ADD CONSTRAINT fk_ipam_lease_pool FOREIGN KEY (pool_id) REFERENCES ipam_pools(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'ipam_discovery_observations' AND c.conname = 'ipam_discovery_observations_snapshot_id_fkey') THEN ALTER TABLE ipam_discovery_observations ADD CONSTRAINT ipam_discovery_observations_snapshot_id_fkey FOREIGN KEY (snapshot_id) REFERENCES ipam_discovery_snapshots(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'ipam_endpoint_collection_states' AND c.conname = 'ipam_endpoint_collection_states_device_id_fkey') THEN ALTER TABLE ipam_endpoint_collection_states ADD CONSTRAINT ipam_endpoint_collection_states_device_id_fkey FOREIGN KEY (device_id) REFERENCES devices(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'ipam_fhrp_group_members' AND c.conname = 'ipam_fhrp_group_members_device_id_fkey') THEN ALTER TABLE ipam_fhrp_group_members ADD CONSTRAINT ipam_fhrp_group_members_device_id_fkey FOREIGN KEY (device_id) REFERENCES devices(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'ipam_fhrp_group_members' AND c.conname = 'ipam_fhrp_group_members_group_id_fkey') THEN ALTER TABLE ipam_fhrp_group_members ADD CONSTRAINT ipam_fhrp_group_members_group_id_fkey FOREIGN KEY (group_id) REFERENCES ipam_fhrp_groups(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'ipam_fhrp_group_members' AND c.conname = 'ipam_fhrp_group_members_interface_id_fkey') THEN ALTER TABLE ipam_fhrp_group_members ADD CONSTRAINT ipam_fhrp_group_members_interface_id_fkey FOREIGN KEY (interface_id) REFERENCES interfaces(id) ON DELETE SET NULL; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'ipam_fhrp_group_vips' AND c.conname = 'ipam_fhrp_group_vips_group_id_fkey') THEN ALTER TABLE ipam_fhrp_group_vips ADD CONSTRAINT ipam_fhrp_group_vips_group_id_fkey FOREIGN KEY (group_id) REFERENCES ipam_fhrp_groups(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'ipam_fhrp_group_vips' AND c.conname = 'ipam_fhrp_group_vips_vip_id_fkey') THEN ALTER TABLE ipam_fhrp_group_vips ADD CONSTRAINT ipam_fhrp_group_vips_vip_id_fkey FOREIGN KEY (vip_id) REFERENCES ipam_vips(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'ipam_fhrp_groups' AND c.conname = 'fk_ipam_fhrp_group_address_space_tenant') THEN ALTER TABLE ipam_fhrp_groups ADD CONSTRAINT fk_ipam_fhrp_group_address_space_tenant FOREIGN KEY (address_space_id, security_tenant_id) REFERENCES ipam_address_spaces(id, security_tenant_id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'ipam_fhrp_groups' AND c.conname = 'ipam_fhrp_groups_security_tenant_id_fkey') THEN ALTER TABLE ipam_fhrp_groups ADD CONSTRAINT ipam_fhrp_groups_security_tenant_id_fkey FOREIGN KEY (security_tenant_id) REFERENCES tenants(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'ipam_pools' AND c.conname = 'fk_ipam_pools_address_space') THEN ALTER TABLE ipam_pools ADD CONSTRAINT fk_ipam_pools_address_space FOREIGN KEY (address_space_id) REFERENCES ipam_address_spaces(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'ipam_pools' AND c.conname = 'ipam_pools_prefix_id_fkey') THEN ALTER TABLE ipam_pools ADD CONSTRAINT ipam_pools_prefix_id_fkey FOREIGN KEY (prefix_id) REFERENCES prefixes(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'ipam_pools' AND c.conname = 'ipam_pools_tenant_id_fkey') THEN ALTER TABLE ipam_pools ADD CONSTRAINT ipam_pools_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES tenants(id) ON DELETE SET NULL; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'ipam_vips' AND c.conname = 'fk_ipam_vips_address_space') THEN ALTER TABLE ipam_vips ADD CONSTRAINT fk_ipam_vips_address_space FOREIGN KEY (address_space_id) REFERENCES ipam_address_spaces(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'ipam_vips' AND c.conname = 'fk_ipam_vips_prefix') THEN ALTER TABLE ipam_vips ADD CONSTRAINT fk_ipam_vips_prefix FOREIGN KEY (prefix_id) REFERENCES prefixes(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'ipam_vips' AND c.conname = 'ipam_vips_device_id_fkey') THEN ALTER TABLE ipam_vips ADD CONSTRAINT ipam_vips_device_id_fkey FOREIGN KEY (device_id) REFERENCES devices(id) ON DELETE SET NULL; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'ipam_vips' AND c.conname = 'ipam_vips_tenant_id_fkey') THEN ALTER TABLE ipam_vips ADD CONSTRAINT ipam_vips_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES tenants(id) ON DELETE SET NULL; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'ipam_vrf_route_targets' AND c.conname = 'ipam_vrf_route_targets_route_target_id_fkey') THEN ALTER TABLE ipam_vrf_route_targets ADD CONSTRAINT ipam_vrf_route_targets_route_target_id_fkey FOREIGN KEY (route_target_id) REFERENCES ipam_route_targets(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'ipam_vrf_route_targets' AND c.conname = 'ipam_vrf_route_targets_vrf_id_fkey') THEN ALTER TABLE ipam_vrf_route_targets ADD CONSTRAINT ipam_vrf_route_targets_vrf_id_fkey FOREIGN KEY (vrf_id) REFERENCES vrfs(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'job_artifacts' AND c.conname = 'job_artifacts_job_id_fkey') THEN ALTER TABLE job_artifacts ADD CONSTRAINT job_artifacts_job_id_fkey FOREIGN KEY (job_id) REFERENCES jobs(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'job_events' AND c.conname = 'job_events_job_id_fkey') THEN ALTER TABLE job_events ADD CONSTRAINT job_events_job_id_fkey FOREIGN KEY (job_id) REFERENCES jobs(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'job_steps' AND c.conname = 'job_steps_job_id_fkey') THEN ALTER TABLE job_steps ADD CONSTRAINT job_steps_job_id_fkey FOREIGN KEY (job_id) REFERENCES jobs(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'job_targets' AND c.conname = 'job_targets_job_id_fkey') THEN ALTER TABLE job_targets ADD CONSTRAINT job_targets_job_id_fkey FOREIGN KEY (job_id) REFERENCES jobs(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'jobs' AND c.conname = 'jobs_device_id_fkey') THEN ALTER TABLE jobs ADD CONSTRAINT jobs_device_id_fkey FOREIGN KEY (device_id) REFERENCES devices(id); END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'kb_product_alias' AND c.conname = 'kb_product_alias_tenant_id_product_model_id_fkey') THEN ALTER TABLE kb_product_alias ADD CONSTRAINT kb_product_alias_tenant_id_product_model_id_fkey FOREIGN KEY (tenant_id, product_model_id) REFERENCES kb_product_model(tenant_id, id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'kb_product_family' AND c.conname = 'kb_product_family_tenant_id_vendor_id_fkey') THEN ALTER TABLE kb_product_family ADD CONSTRAINT kb_product_family_tenant_id_vendor_id_fkey FOREIGN KEY (tenant_id, vendor_id) REFERENCES kb_vendor(tenant_id, id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'kb_product_model' AND c.conname = 'kb_product_model_tenant_id_series_id_fkey') THEN ALTER TABLE kb_product_model ADD CONSTRAINT kb_product_model_tenant_id_series_id_fkey FOREIGN KEY (tenant_id, series_id) REFERENCES kb_product_series(tenant_id, id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'kb_product_series' AND c.conname = 'kb_product_series_tenant_id_family_id_fkey') THEN ALTER TABLE kb_product_series ADD CONSTRAINT kb_product_series_tenant_id_family_id_fkey FOREIGN KEY (tenant_id, family_id) REFERENCES kb_product_family(tenant_id, id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'librenms_device_bindings' AND c.conname = 'librenms_device_bindings_asset_id_fkey') THEN ALTER TABLE librenms_device_bindings ADD CONSTRAINT librenms_device_bindings_asset_id_fkey FOREIGN KEY (asset_id) REFERENCES physical_assets(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'librenms_device_bindings' AND c.conname = 'librenms_device_bindings_device_id_fkey') THEN ALTER TABLE librenms_device_bindings ADD CONSTRAINT librenms_device_bindings_device_id_fkey FOREIGN KEY (device_id) REFERENCES devices(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'librenms_device_bindings' AND c.conname = 'librenms_device_bindings_instance_id_fkey') THEN ALTER TABLE librenms_device_bindings ADD CONSTRAINT librenms_device_bindings_instance_id_fkey FOREIGN KEY (instance_id) REFERENCES librenms_instances(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'librenms_instances' AND c.conname = 'librenms_instances_token_credential_id_fkey') THEN ALTER TABLE librenms_instances ADD CONSTRAINT librenms_instances_token_credential_id_fkey FOREIGN KEY (token_credential_id) REFERENCES credentials(id) ON DELETE SET NULL; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'links' AND c.conname = 'links_source_device_id_fkey') THEN ALTER TABLE links ADD CONSTRAINT links_source_device_id_fkey FOREIGN KEY (source_device_id) REFERENCES devices(id); END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'links' AND c.conname = 'links_target_device_id_fkey') THEN ALTER TABLE links ADD CONSTRAINT links_target_device_id_fkey FOREIGN KEY (target_device_id) REFERENCES devices(id); END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'locations' AND c.conname = 'locations_parent_id_fkey') THEN ALTER TABLE locations ADD CONSTRAINT locations_parent_id_fkey FOREIGN KEY (parent_id) REFERENCES locations(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'locations' AND c.conname = 'locations_site_id_fkey') THEN ALTER TABLE locations ADD CONSTRAINT locations_site_id_fkey FOREIGN KEY (site_id) REFERENCES sites(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'locator_history' AND c.conname = 'locator_history_run_id_fkey') THEN ALTER TABLE locator_history ADD CONSTRAINT locator_history_run_id_fkey FOREIGN KEY (run_id) REFERENCES locator_runs(id) ON DELETE SET NULL; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'locator_observations' AND c.conname = 'locator_observations_device_id_fkey') THEN ALTER TABLE locator_observations ADD CONSTRAINT locator_observations_device_id_fkey FOREIGN KEY (device_id) REFERENCES devices(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'locator_observations' AND c.conname = 'locator_observations_query_task_id_fkey') THEN ALTER TABLE locator_observations ADD CONSTRAINT locator_observations_query_task_id_fkey FOREIGN KEY (query_task_id) REFERENCES locator_query_tasks(id) ON DELETE SET NULL; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'locator_query_tasks' AND c.conname = 'locator_query_tasks_device_id_fkey') THEN ALTER TABLE locator_query_tasks ADD CONSTRAINT locator_query_tasks_device_id_fkey FOREIGN KEY (device_id) REFERENCES devices(id) ON DELETE SET NULL; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'locator_run_tasks' AND c.conname = 'locator_run_tasks_run_id_fkey') THEN ALTER TABLE locator_run_tasks ADD CONSTRAINT locator_run_tasks_run_id_fkey FOREIGN KEY (run_id) REFERENCES locator_runs(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'locator_run_tasks' AND c.conname = 'locator_run_tasks_task_id_fkey') THEN ALTER TABLE locator_run_tasks ADD CONSTRAINT locator_run_tasks_task_id_fkey FOREIGN KEY (task_id) REFERENCES locator_query_tasks(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'mac_table' AND c.conname = 'mac_table_device_id_fkey') THEN ALTER TABLE mac_table ADD CONSTRAINT mac_table_device_id_fkey FOREIGN KEY (device_id) REFERENCES devices(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'monitoring_collection_assignments' AND c.conname = 'monitoring_collection_assignments_collector_id_fkey') THEN ALTER TABLE monitoring_collection_assignments ADD CONSTRAINT monitoring_collection_assignments_collector_id_fkey FOREIGN KEY (collector_id) REFERENCES monitoring_collectors(id); END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'monitoring_collection_assignments' AND c.conname = 'monitoring_collection_assignments_module_variant_id_fkey') THEN ALTER TABLE monitoring_collection_assignments ADD CONSTRAINT monitoring_collection_assignments_module_variant_id_fkey FOREIGN KEY (module_variant_id) REFERENCES snmp_module_variants(id); END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'monitoring_config_versions' AND c.conname = 'monitoring_config_versions_collector_id_fkey') THEN ALTER TABLE monitoring_config_versions ADD CONSTRAINT monitoring_config_versions_collector_id_fkey FOREIGN KEY (collector_id) REFERENCES monitoring_collectors(id); END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'monitoring_incident_alerts' AND c.conname = 'monitoring_incident_alerts_alert_id_fkey') THEN ALTER TABLE monitoring_incident_alerts ADD CONSTRAINT monitoring_incident_alerts_alert_id_fkey FOREIGN KEY (alert_id) REFERENCES alert_events(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'monitoring_incident_alerts' AND c.conname = 'monitoring_incident_alerts_incident_id_fkey') THEN ALTER TABLE monitoring_incident_alerts ADD CONSTRAINT monitoring_incident_alerts_incident_id_fkey FOREIGN KEY (incident_id) REFERENCES monitoring_incidents(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'monitoring_incident_timeline' AND c.conname = 'monitoring_incident_timeline_incident_id_fkey') THEN ALTER TABLE monitoring_incident_timeline ADD CONSTRAINT monitoring_incident_timeline_incident_id_fkey FOREIGN KEY (incident_id) REFERENCES monitoring_incidents(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'monitoring_target_snapshots' AND c.conname = 'monitoring_target_snapshots_collector_id_fkey') THEN ALTER TABLE monitoring_target_snapshots ADD CONSTRAINT monitoring_target_snapshots_collector_id_fkey FOREIGN KEY (collector_id) REFERENCES monitoring_collectors(id); END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'neighbor_table' AND c.conname = 'neighbor_table_device_id_fkey') THEN ALTER TABLE neighbor_table ADD CONSTRAINT neighbor_table_device_id_fkey FOREIGN KEY (device_id) REFERENCES devices(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'network_device_access_slots' AND c.conname = 'network_device_access_slots_canonical_device_id_fkey') THEN ALTER TABLE network_device_access_slots ADD CONSTRAINT network_device_access_slots_canonical_device_id_fkey FOREIGN KEY (canonical_device_id) REFERENCES devices(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'odf_frames' AND c.conname = 'odf_frames_site_id_fkey') THEN ALTER TABLE odf_frames ADD CONSTRAINT odf_frames_site_id_fkey FOREIGN KEY (site_id) REFERENCES sites(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'odf_ports' AND c.conname = 'odf_ports_frame_id_fkey') THEN ALTER TABLE odf_ports ADD CONSTRAINT odf_ports_frame_id_fkey FOREIGN KEY (frame_id) REFERENCES odf_frames(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'odf_ports' AND c.conname = 'odf_ports_tray_id_fkey') THEN ALTER TABLE odf_ports ADD CONSTRAINT odf_ports_tray_id_fkey FOREIGN KEY (tray_id) REFERENCES odf_trays(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'odf_trays' AND c.conname = 'odf_trays_frame_id_fkey') THEN ALTER TABLE odf_trays ADD CONSTRAINT odf_trays_frame_id_fkey FOREIGN KEY (frame_id) REFERENCES odf_frames(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'pam_access_requests' AND c.conname = 'pam_access_requests_asset_id_fkey') THEN ALTER TABLE pam_access_requests ADD CONSTRAINT pam_access_requests_asset_id_fkey FOREIGN KEY (asset_id) REFERENCES physical_assets(id) ON DELETE SET NULL; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'pam_command_outputs' AND c.conname = 'pam_command_outputs_command_event_id_fkey') THEN ALTER TABLE pam_command_outputs ADD CONSTRAINT pam_command_outputs_command_event_id_fkey FOREIGN KEY (command_event_id) REFERENCES pam_command_events(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'pam_session_tokens' AND c.conname = 'pam_session_tokens_asset_id_fkey') THEN ALTER TABLE pam_session_tokens ADD CONSTRAINT pam_session_tokens_asset_id_fkey FOREIGN KEY (asset_id) REFERENCES physical_assets(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'pam_session_tokens' AND c.conname = 'pam_session_tokens_request_id_fkey') THEN ALTER TABLE pam_session_tokens ADD CONSTRAINT pam_session_tokens_request_id_fkey FOREIGN KEY (request_id) REFERENCES pam_access_requests(id); END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'pam_sessions' AND c.conname = 'pam_sessions_asset_id_fkey') THEN ALTER TABLE pam_sessions ADD CONSTRAINT pam_sessions_asset_id_fkey FOREIGN KEY (asset_id) REFERENCES physical_assets(id) ON DELETE SET NULL; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'pam_sessions' AND c.conname = 'pam_sessions_storage_config_id_fkey') THEN ALTER TABLE pam_sessions ADD CONSTRAINT pam_sessions_storage_config_id_fkey FOREIGN KEY (storage_config_id) REFERENCES storage_provider_configs(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'parser_template_audit_logs' AND c.conname = 'parser_template_audit_logs_template_id_fkey') THEN ALTER TABLE parser_template_audit_logs ADD CONSTRAINT parser_template_audit_logs_template_id_fkey FOREIGN KEY (template_id) REFERENCES parser_templates(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'parser_template_audit_logs' AND c.conname = 'parser_template_audit_logs_version_id_fkey') THEN ALTER TABLE parser_template_audit_logs ADD CONSTRAINT parser_template_audit_logs_version_id_fkey FOREIGN KEY (version_id) REFERENCES parser_template_versions(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'parser_template_versions' AND c.conname = 'parser_template_versions_template_id_fkey') THEN ALTER TABLE parser_template_versions ADD CONSTRAINT parser_template_versions_template_id_fkey FOREIGN KEY (template_id) REFERENCES parser_templates(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'parser_templates' AND c.conname = 'parser_templates_platform_profile_id_fkey') THEN ALTER TABLE parser_templates ADD CONSTRAINT parser_templates_platform_profile_id_fkey FOREIGN KEY (platform_profile_id) REFERENCES platform_profiles(id) ON DELETE SET NULL; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'parser_test_samples' AND c.conname = 'parser_test_samples_template_version_id_fkey') THEN ALTER TABLE parser_test_samples ADD CONSTRAINT parser_test_samples_template_version_id_fkey FOREIGN KEY (template_version_id) REFERENCES parser_template_versions(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'performance_metrics' AND c.conname = 'performance_metrics_device_id_fkey') THEN ALTER TABLE performance_metrics ADD CONSTRAINT performance_metrics_device_id_fkey FOREIGN KEY (device_id) REFERENCES devices(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'platform_identification_rules' AND c.conname = 'platform_identification_rules_platform_profile_id_fkey') THEN ALTER TABLE platform_identification_rules ADD CONSTRAINT platform_identification_rules_platform_profile_id_fkey FOREIGN KEY (platform_profile_id) REFERENCES platform_profiles(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'platform_profiles' AND c.conname = 'fk_platform_profiles_current_release') THEN ALTER TABLE platform_profiles ADD CONSTRAINT fk_platform_profiles_current_release FOREIGN KEY (current_release_id) REFERENCES platform_releases(id) ON DELETE SET NULL NOT VALID; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'platform_release_actions' AND c.conname = 'platform_release_actions_action_code_fkey') THEN ALTER TABLE platform_release_actions ADD CONSTRAINT platform_release_actions_action_code_fkey FOREIGN KEY (action_code) REFERENCES action_definitions(action_code) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'platform_release_actions' AND c.conname = 'platform_release_actions_release_id_fkey') THEN ALTER TABLE platform_release_actions ADD CONSTRAINT platform_release_actions_release_id_fkey FOREIGN KEY (release_id) REFERENCES platform_releases(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'platform_release_audit_logs' AND c.conname = 'platform_release_audit_logs_release_id_fkey') THEN ALTER TABLE platform_release_audit_logs ADD CONSTRAINT platform_release_audit_logs_release_id_fkey FOREIGN KEY (release_id) REFERENCES platform_releases(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'platform_releases' AND c.conname = 'platform_releases_profile_id_fkey') THEN ALTER TABLE platform_releases ADD CONSTRAINT platform_releases_profile_id_fkey FOREIGN KEY (profile_id) REFERENCES platform_profiles(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'playbook_execution_approvals' AND c.conname = 'playbook_execution_approvals_execution_id_fkey') THEN ALTER TABLE playbook_execution_approvals ADD CONSTRAINT playbook_execution_approvals_execution_id_fkey FOREIGN KEY (execution_id) REFERENCES playbook_executions(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'prefix_classification_history' AND c.conname = 'prefix_classification_history_prefix_id_fkey') THEN ALTER TABLE prefix_classification_history ADD CONSTRAINT prefix_classification_history_prefix_id_fkey FOREIGN KEY (prefix_id) REFERENCES prefixes(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'prefix_observations' AND c.conname = 'prefix_observations_prefix_id_fkey') THEN ALTER TABLE prefix_observations ADD CONSTRAINT prefix_observations_prefix_id_fkey FOREIGN KEY (prefix_id) REFERENCES prefixes(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'prefixes' AND c.conname = 'prefixes_address_space_id_fkey') THEN ALTER TABLE prefixes ADD CONSTRAINT prefixes_address_space_id_fkey FOREIGN KEY (address_space_id) REFERENCES ipam_address_spaces(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'prefixes' AND c.conname = 'prefixes_site_id_fkey') THEN ALTER TABLE prefixes ADD CONSTRAINT prefixes_site_id_fkey FOREIGN KEY (site_id) REFERENCES sites(id) ON DELETE SET NULL; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'prefixes' AND c.conname = 'prefixes_tenant_id_fkey') THEN ALTER TABLE prefixes ADD CONSTRAINT prefixes_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES tenants(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'prefixes' AND c.conname = 'prefixes_vlan_id_fkey') THEN ALTER TABLE prefixes ADD CONSTRAINT prefixes_vlan_id_fkey FOREIGN KEY (vlan_id) REFERENCES vlans(id) ON DELETE SET NULL; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'prefixes' AND c.conname = 'prefixes_vrf_id_fkey') THEN ALTER TABLE prefixes ADD CONSTRAINT prefixes_vrf_id_fkey FOREIGN KEY (vrf_id) REFERENCES vrfs(id) ON DELETE SET NULL; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'rack_devices' AND c.conname = 'rack_devices_device_type_id_fkey') THEN ALTER TABLE rack_devices ADD CONSTRAINT rack_devices_device_type_id_fkey FOREIGN KEY (device_type_id) REFERENCES device_types(id); END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'rack_devices' AND c.conname = 'rack_devices_rack_id_fkey') THEN ALTER TABLE rack_devices ADD CONSTRAINT rack_devices_rack_id_fkey FOREIGN KEY (rack_id) REFERENCES racks(id); END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'rack_devices' AND c.conname = 'rack_devices_stack_member_id_fkey') THEN ALTER TABLE rack_devices ADD CONSTRAINT rack_devices_stack_member_id_fkey FOREIGN KEY (stack_member_id) REFERENCES asset_stack_members(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'rack_location_backfill_records' AND c.conname = 'rack_location_backfill_records_location_id_fkey') THEN ALTER TABLE rack_location_backfill_records ADD CONSTRAINT rack_location_backfill_records_location_id_fkey FOREIGN KEY (location_id) REFERENCES locations(id) ON DELETE SET NULL; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'racks' AND c.conname = 'racks_location_id_fkey') THEN ALTER TABLE racks ADD CONSTRAINT racks_location_id_fkey FOREIGN KEY (location_id) REFERENCES locations(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'racks' AND c.conname = 'racks_site_id_fkey') THEN ALTER TABLE racks ADD CONSTRAINT racks_site_id_fkey FOREIGN KEY (site_id) REFERENCES sites(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'reconciliation_actions' AND c.conname = 'reconciliation_actions_finding_id_fkey') THEN ALTER TABLE reconciliation_actions ADD CONSTRAINT reconciliation_actions_finding_id_fkey FOREIGN KEY (finding_id) REFERENCES reconciliation_findings(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'reconciliation_findings' AND c.conname = 'reconciliation_findings_observation_id_fkey') THEN ALTER TABLE reconciliation_findings ADD CONSTRAINT reconciliation_findings_observation_id_fkey FOREIGN KEY (observation_id) REFERENCES discovery_observations(id) ON DELETE SET NULL; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'reconciliation_findings' AND c.conname = 'reconciliation_findings_run_id_fkey') THEN ALTER TABLE reconciliation_findings ADD CONSTRAINT reconciliation_findings_run_id_fkey FOREIGN KEY (run_id) REFERENCES reconciliation_runs(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'reconciliation_runs' AND c.conname = 'reconciliation_runs_discovery_run_id_fkey') THEN ALTER TABLE reconciliation_runs ADD CONSTRAINT reconciliation_runs_discovery_run_id_fkey FOREIGN KEY (discovery_run_id) REFERENCES discovery_runs(id) ON DELETE SET NULL; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'route_table' AND c.conname = 'route_table_device_id_fkey') THEN ALTER TABLE route_table ADD CONSTRAINT route_table_device_id_fkey FOREIGN KEY (device_id) REFERENCES devices(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'routing_neighbors' AND c.conname = 'routing_neighbors_device_id_fkey') THEN ALTER TABLE routing_neighbors ADD CONSTRAINT routing_neighbors_device_id_fkey FOREIGN KEY (device_id) REFERENCES devices(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'scheduled_job_runs' AND c.conname = 'scheduled_job_runs_grant_id_fkey') THEN ALTER TABLE scheduled_job_runs ADD CONSTRAINT scheduled_job_runs_grant_id_fkey FOREIGN KEY (grant_id) REFERENCES scheduled_job_authorization_grants(grant_id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'service_catalog_versions' AND c.conname = 'service_catalog_versions_approval_group_id_fkey') THEN ALTER TABLE service_catalog_versions ADD CONSTRAINT service_catalog_versions_approval_group_id_fkey FOREIGN KEY (approval_group_id) REFERENCES ticket_assignment_groups(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'service_catalog_versions' AND c.conname = 'service_catalog_versions_assignment_group_id_fkey') THEN ALTER TABLE service_catalog_versions ADD CONSTRAINT service_catalog_versions_assignment_group_id_fkey FOREIGN KEY (assignment_group_id) REFERENCES ticket_assignment_groups(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'service_catalog_versions' AND c.conname = 'service_catalog_versions_catalog_item_id_fkey') THEN ALTER TABLE service_catalog_versions ADD CONSTRAINT service_catalog_versions_catalog_item_id_fkey FOREIGN KEY (catalog_item_id) REFERENCES service_catalog_items(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'service_catalog_versions' AND c.conname = 'service_catalog_versions_sla_policy_version_id_fkey') THEN ALTER TABLE service_catalog_versions ADD CONSTRAINT service_catalog_versions_sla_policy_version_id_fkey FOREIGN KEY (sla_policy_version_id) REFERENCES ticket_sla_policy_versions(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'service_request_change_order_links' AND c.conname = 'service_request_change_order_links_change_order_id_fkey') THEN ALTER TABLE service_request_change_order_links ADD CONSTRAINT service_request_change_order_links_change_order_id_fkey FOREIGN KEY (change_order_id) REFERENCES change_orders(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'service_request_change_order_links' AND c.conname = 'service_request_change_order_links_service_request_id_fkey') THEN ALTER TABLE service_request_change_order_links ADD CONSTRAINT service_request_change_order_links_service_request_id_fkey FOREIGN KEY (service_request_id) REFERENCES service_requests(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'service_request_events' AND c.conname = 'service_request_events_request_id_fkey') THEN ALTER TABLE service_request_events ADD CONSTRAINT service_request_events_request_id_fkey FOREIGN KEY (request_id) REFERENCES service_requests(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'service_requests' AND c.conname = 'service_requests_approval_group_id_fkey') THEN ALTER TABLE service_requests ADD CONSTRAINT service_requests_approval_group_id_fkey FOREIGN KEY (approval_group_id) REFERENCES ticket_assignment_groups(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'service_requests' AND c.conname = 'service_requests_assignee_id_fkey') THEN ALTER TABLE service_requests ADD CONSTRAINT service_requests_assignee_id_fkey FOREIGN KEY (assignee_id) REFERENCES users(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'service_requests' AND c.conname = 'service_requests_assignment_group_id_fkey') THEN ALTER TABLE service_requests ADD CONSTRAINT service_requests_assignment_group_id_fkey FOREIGN KEY (assignment_group_id) REFERENCES ticket_assignment_groups(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'service_requests' AND c.conname = 'service_requests_catalog_item_id_fkey') THEN ALTER TABLE service_requests ADD CONSTRAINT service_requests_catalog_item_id_fkey FOREIGN KEY (catalog_item_id) REFERENCES service_catalog_items(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'service_requests' AND c.conname = 'service_requests_catalog_version_id_fkey') THEN ALTER TABLE service_requests ADD CONSTRAINT service_requests_catalog_version_id_fkey FOREIGN KEY (catalog_version_id) REFERENCES service_catalog_versions(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'service_requests' AND c.conname = 'service_requests_requester_id_fkey') THEN ALTER TABLE service_requests ADD CONSTRAINT service_requests_requester_id_fkey FOREIGN KEY (requester_id) REFERENCES users(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'sites' AND c.conname = 'sites_tenant_id_fkey') THEN ALTER TABLE sites ADD CONSTRAINT sites_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES tenants(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'snmp_device_discoveries' AND c.conname = 'snmp_device_discoveries_device_id_fkey') THEN ALTER TABLE snmp_device_discoveries ADD CONSTRAINT snmp_device_discoveries_device_id_fkey FOREIGN KEY (device_id) REFERENCES devices(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'snmp_hardware_capabilities' AND c.conname = 'snmp_hardware_capabilities_device_id_fkey') THEN ALTER TABLE snmp_hardware_capabilities ADD CONSTRAINT snmp_hardware_capabilities_device_id_fkey FOREIGN KEY (device_id) REFERENCES devices(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'snmp_hardware_discovery_runs' AND c.conname = 'snmp_hardware_discovery_runs_device_id_fkey') THEN ALTER TABLE snmp_hardware_discovery_runs ADD CONSTRAINT snmp_hardware_discovery_runs_device_id_fkey FOREIGN KEY (device_id) REFERENCES devices(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'snmp_hardware_sensors' AND c.conname = 'snmp_hardware_sensors_device_id_fkey') THEN ALTER TABLE snmp_hardware_sensors ADD CONSTRAINT snmp_hardware_sensors_device_id_fkey FOREIGN KEY (device_id) REFERENCES devices(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'snmp_interface_counter_samples' AND c.conname = 'snmp_interface_counter_samples_device_id_fkey') THEN ALTER TABLE snmp_interface_counter_samples ADD CONSTRAINT snmp_interface_counter_samples_device_id_fkey FOREIGN KEY (device_id) REFERENCES devices(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'snmp_metric_counter_samples' AND c.conname = 'snmp_metric_counter_samples_device_id_fkey') THEN ALTER TABLE snmp_metric_counter_samples ADD CONSTRAINT snmp_metric_counter_samples_device_id_fkey FOREIGN KEY (device_id) REFERENCES devices(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'snmp_mib_nodes' AND c.conname = 'snmp_mib_nodes_mib_id_fkey') THEN ALTER TABLE snmp_mib_nodes ADD CONSTRAINT snmp_mib_nodes_mib_id_fkey FOREIGN KEY (mib_id) REFERENCES snmp_mibs(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'snmp_module_variants' AND c.conname = 'snmp_module_variants_module_id_fkey') THEN ALTER TABLE snmp_module_variants ADD CONSTRAINT snmp_module_variants_module_id_fkey FOREIGN KEY (module_id) REFERENCES snmp_modules(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'spatial_layout_items' AND c.conname = 'spatial_layout_items_anchor_location_id_fkey') THEN ALTER TABLE spatial_layout_items ADD CONSTRAINT spatial_layout_items_anchor_location_id_fkey FOREIGN KEY (anchor_location_id) REFERENCES locations(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'spatial_layout_items' AND c.conname = 'spatial_layout_items_plan_id_fkey') THEN ALTER TABLE spatial_layout_items ADD CONSTRAINT spatial_layout_items_plan_id_fkey FOREIGN KEY (plan_id) REFERENCES spatial_plans(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'spatial_layout_items' AND c.conname = 'spatial_layout_items_rack_id_fkey') THEN ALTER TABLE spatial_layout_items ADD CONSTRAINT spatial_layout_items_rack_id_fkey FOREIGN KEY (rack_id) REFERENCES racks(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'spatial_plans' AND c.conname = 'spatial_plans_location_id_fkey') THEN ALTER TABLE spatial_plans ADD CONSTRAINT spatial_plans_location_id_fkey FOREIGN KEY (location_id) REFERENCES locations(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'spatial_plans' AND c.conname = 'spatial_plans_site_id_fkey') THEN ALTER TABLE spatial_plans ADD CONSTRAINT spatial_plans_site_id_fkey FOREIGN KEY (site_id) REFERENCES sites(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'storage_usage_bindings' AND c.conname = 'storage_usage_bindings_provider_id_fkey') THEN ALTER TABLE storage_usage_bindings ADD CONSTRAINT storage_usage_bindings_provider_id_fkey FOREIGN KEY (provider_id) REFERENCES storage_provider_configs(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'tag_assignments' AND c.conname = 'tag_assignments_tag_id_fkey') THEN ALTER TABLE tag_assignments ADD CONSTRAINT tag_assignments_tag_id_fkey FOREIGN KEY (tag_id) REFERENCES tag_definitions(id); END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'tag_definitions' AND c.conname = 'tag_definitions_category_fkey') THEN ALTER TABLE tag_definitions ADD CONSTRAINT tag_definitions_category_fkey FOREIGN KEY (category) REFERENCES tag_categories(code); END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'telemetry_config_jobs' AND c.conname = 'fk_telemetry_config_jobs_device_config_tenant') THEN ALTER TABLE telemetry_config_jobs ADD CONSTRAINT fk_telemetry_config_jobs_device_config_tenant FOREIGN KEY (device_config_id, tenant_id) REFERENCES telemetry_device_configs(id, tenant_id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'telemetry_config_jobs' AND c.conname = 'fk_telemetry_config_jobs_subscription_tenant') THEN ALTER TABLE telemetry_config_jobs ADD CONSTRAINT fk_telemetry_config_jobs_subscription_tenant FOREIGN KEY (subscription_id, tenant_id) REFERENCES telemetry_subscriptions(id, tenant_id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'telemetry_config_jobs' AND c.conname = 'fk_telemetry_config_jobs_telemetry_collector') THEN ALTER TABLE telemetry_config_jobs ADD CONSTRAINT fk_telemetry_config_jobs_telemetry_collector FOREIGN KEY (collector_id) REFERENCES telemetry_collectors(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'telemetry_config_jobs' AND c.conname = 'telemetry_config_jobs_tenant_id_fkey') THEN ALTER TABLE telemetry_config_jobs ADD CONSTRAINT telemetry_config_jobs_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES tenants(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'telemetry_device_configs' AND c.conname = 'fk_telemetry_device_configs_device_asset') THEN ALTER TABLE telemetry_device_configs ADD CONSTRAINT fk_telemetry_device_configs_device_asset FOREIGN KEY (device_id, asset_id) REFERENCES devices(id, asset_id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'telemetry_device_configs' AND c.conname = 'fk_telemetry_device_configs_device_tenant') THEN ALTER TABLE telemetry_device_configs ADD CONSTRAINT fk_telemetry_device_configs_device_tenant FOREIGN KEY (device_id, tenant_id) REFERENCES devices(id, tenant_id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'telemetry_device_configs' AND c.conname = 'fk_telemetry_device_configs_telemetry_collector') THEN ALTER TABLE telemetry_device_configs ADD CONSTRAINT fk_telemetry_device_configs_telemetry_collector FOREIGN KEY (collector_id) REFERENCES telemetry_collectors(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'telemetry_device_configs' AND c.conname = 'fk_telemetry_device_configs_tls_tenant') THEN ALTER TABLE telemetry_device_configs ADD CONSTRAINT fk_telemetry_device_configs_tls_tenant FOREIGN KEY (tls_profile_id, tenant_id) REFERENCES telemetry_tls_profiles(id, tenant_id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'telemetry_device_configs' AND c.conname = 'telemetry_device_configs_asset_id_fkey') THEN ALTER TABLE telemetry_device_configs ADD CONSTRAINT telemetry_device_configs_asset_id_fkey FOREIGN KEY (asset_id) REFERENCES physical_assets(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'telemetry_device_configs' AND c.conname = 'telemetry_device_configs_credential_id_fkey') THEN ALTER TABLE telemetry_device_configs ADD CONSTRAINT telemetry_device_configs_credential_id_fkey FOREIGN KEY (credential_id) REFERENCES credentials(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'telemetry_device_configs' AND c.conname = 'telemetry_device_configs_profile_id_fkey') THEN ALTER TABLE telemetry_device_configs ADD CONSTRAINT telemetry_device_configs_profile_id_fkey FOREIGN KEY (profile_id) REFERENCES telemetry_protocol_profiles(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'telemetry_device_configs' AND c.conname = 'telemetry_device_configs_tenant_id_fkey') THEN ALTER TABLE telemetry_device_configs ADD CONSTRAINT telemetry_device_configs_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES tenants(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'telemetry_subscription_runtime' AND c.conname = 'fk_telemetry_subscription_runtime_subscription_tenant') THEN ALTER TABLE telemetry_subscription_runtime ADD CONSTRAINT fk_telemetry_subscription_runtime_subscription_tenant FOREIGN KEY (subscription_id, tenant_id) REFERENCES telemetry_subscriptions(id, tenant_id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'telemetry_subscription_runtime' AND c.conname = 'telemetry_subscription_runtime_tenant_id_fkey') THEN ALTER TABLE telemetry_subscription_runtime ADD CONSTRAINT telemetry_subscription_runtime_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES tenants(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'telemetry_subscription_templates' AND c.conname = 'telemetry_subscription_templates_profile_id_fkey') THEN ALTER TABLE telemetry_subscription_templates ADD CONSTRAINT telemetry_subscription_templates_profile_id_fkey FOREIGN KEY (profile_id) REFERENCES telemetry_protocol_profiles(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'telemetry_subscription_templates' AND c.conname = 'telemetry_subscription_templates_tenant_id_fkey') THEN ALTER TABLE telemetry_subscription_templates ADD CONSTRAINT telemetry_subscription_templates_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES tenants(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'telemetry_subscriptions' AND c.conname = 'fk_telemetry_subscriptions_config_tenant') THEN ALTER TABLE telemetry_subscriptions ADD CONSTRAINT fk_telemetry_subscriptions_config_tenant FOREIGN KEY (config_id, tenant_id) REFERENCES telemetry_device_configs(id, tenant_id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'telemetry_subscriptions' AND c.conname = 'fk_telemetry_subscriptions_template_tenant_version') THEN ALTER TABLE telemetry_subscriptions ADD CONSTRAINT fk_telemetry_subscriptions_template_tenant_version FOREIGN KEY (template_id, tenant_id, template_version) REFERENCES telemetry_subscription_templates(id, tenant_id, version) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'telemetry_subscriptions' AND c.conname = 'telemetry_subscriptions_tenant_id_fkey') THEN ALTER TABLE telemetry_subscriptions ADD CONSTRAINT telemetry_subscriptions_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES tenants(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'telemetry_tls_profiles' AND c.conname = 'telemetry_tls_profiles_tenant_id_fkey') THEN ALTER TABLE telemetry_tls_profiles ADD CONSTRAINT telemetry_tls_profiles_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES tenants(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'ticket_assignment_group_members' AND c.conname = 'ticket_assignment_group_members_group_id_fkey') THEN ALTER TABLE ticket_assignment_group_members ADD CONSTRAINT ticket_assignment_group_members_group_id_fkey FOREIGN KEY (group_id) REFERENCES ticket_assignment_groups(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'ticket_assignment_group_members' AND c.conname = 'ticket_assignment_group_members_user_id_fkey') THEN ALTER TABLE ticket_assignment_group_members ADD CONSTRAINT ticket_assignment_group_members_user_id_fkey FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'ticket_notification_attempts' AND c.conname = 'ticket_notification_attempts_outbox_id_fkey') THEN ALTER TABLE ticket_notification_attempts ADD CONSTRAINT ticket_notification_attempts_outbox_id_fkey FOREIGN KEY (outbox_id) REFERENCES ticket_notification_outbox(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'ticket_notification_outbox' AND c.conname = 'ticket_notification_outbox_incident_ticket_id_fkey') THEN ALTER TABLE ticket_notification_outbox ADD CONSTRAINT ticket_notification_outbox_incident_ticket_id_fkey FOREIGN KEY (incident_ticket_id) REFERENCES incident_tickets(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'ticket_notification_outbox' AND c.conname = 'ticket_notification_outbox_recipient_user_id_fkey') THEN ALTER TABLE ticket_notification_outbox ADD CONSTRAINT ticket_notification_outbox_recipient_user_id_fkey FOREIGN KEY (recipient_user_id) REFERENCES users(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'ticket_notification_outbox' AND c.conname = 'ticket_notification_outbox_service_request_id_fkey') THEN ALTER TABLE ticket_notification_outbox ADD CONSTRAINT ticket_notification_outbox_service_request_id_fkey FOREIGN KEY (service_request_id) REFERENCES service_requests(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'ticket_sla_clocks' AND c.conname = 'ticket_sla_clocks_incident_ticket_id_fkey') THEN ALTER TABLE ticket_sla_clocks ADD CONSTRAINT ticket_sla_clocks_incident_ticket_id_fkey FOREIGN KEY (incident_ticket_id) REFERENCES incident_tickets(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'ticket_sla_clocks' AND c.conname = 'ticket_sla_clocks_policy_version_id_fkey') THEN ALTER TABLE ticket_sla_clocks ADD CONSTRAINT ticket_sla_clocks_policy_version_id_fkey FOREIGN KEY (policy_version_id) REFERENCES ticket_sla_policy_versions(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'ticket_sla_clocks' AND c.conname = 'ticket_sla_clocks_service_request_id_fkey') THEN ALTER TABLE ticket_sla_clocks ADD CONSTRAINT ticket_sla_clocks_service_request_id_fkey FOREIGN KEY (service_request_id) REFERENCES service_requests(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'ticket_sla_events' AND c.conname = 'ticket_sla_events_clock_id_fkey') THEN ALTER TABLE ticket_sla_events ADD CONSTRAINT ticket_sla_events_clock_id_fkey FOREIGN KEY (clock_id) REFERENCES ticket_sla_clocks(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'ticket_sla_policy_assignments' AND c.conname = 'ticket_sla_policy_assignments_policy_version_id_fkey') THEN ALTER TABLE ticket_sla_policy_assignments ADD CONSTRAINT ticket_sla_policy_assignments_policy_version_id_fkey FOREIGN KEY (policy_version_id) REFERENCES ticket_sla_policy_versions(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'ticket_sla_policy_versions' AND c.conname = 'ticket_sla_policy_versions_calendar_version_id_fkey') THEN ALTER TABLE ticket_sla_policy_versions ADD CONSTRAINT ticket_sla_policy_versions_calendar_version_id_fkey FOREIGN KEY (calendar_version_id) REFERENCES ticket_work_calendar_versions(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'ticket_sla_policy_versions' AND c.conname = 'ticket_sla_policy_versions_policy_id_fkey') THEN ALTER TABLE ticket_sla_policy_versions ADD CONSTRAINT ticket_sla_policy_versions_policy_id_fkey FOREIGN KEY (policy_id) REFERENCES ticket_sla_policies(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'ticket_work_calendar_versions' AND c.conname = 'ticket_work_calendar_versions_calendar_id_fkey') THEN ALTER TABLE ticket_work_calendar_versions ADD CONSTRAINT ticket_work_calendar_versions_calendar_id_fkey FOREIGN KEY (calendar_id) REFERENCES ticket_work_calendars(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'topology_device_icon_defaults' AND c.conname = 'topology_device_icon_defaults_icon_id_fkey') THEN ALTER TABLE topology_device_icon_defaults ADD CONSTRAINT topology_device_icon_defaults_icon_id_fkey FOREIGN KEY (icon_id) REFERENCES topology_device_icons(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'topology_device_icon_overrides' AND c.conname = 'topology_device_icon_overrides_device_id_fkey') THEN ALTER TABLE topology_device_icon_overrides ADD CONSTRAINT topology_device_icon_overrides_device_id_fkey FOREIGN KEY (device_id) REFERENCES devices(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'topology_device_icon_overrides' AND c.conname = 'topology_device_icon_overrides_icon_id_fkey') THEN ALTER TABLE topology_device_icon_overrides ADD CONSTRAINT topology_device_icon_overrides_icon_id_fkey FOREIGN KEY (icon_id) REFERENCES topology_device_icons(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'topology_device_icons' AND c.conname = 'topology_device_icons_storage_config_id_fkey') THEN ALTER TABLE topology_device_icons ADD CONSTRAINT topology_device_icons_storage_config_id_fkey FOREIGN KEY (storage_config_id) REFERENCES storage_provider_configs(id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'topology_device_lldp_snapshots' AND c.conname = 'topology_device_lldp_snapshots_device_id_fkey') THEN ALTER TABLE topology_device_lldp_snapshots ADD CONSTRAINT topology_device_lldp_snapshots_device_id_fkey FOREIGN KEY (device_id) REFERENCES devices(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'topology_discovery_run_devices' AND c.conname = 'topology_discovery_run_devices_device_id_fkey') THEN ALTER TABLE topology_discovery_run_devices ADD CONSTRAINT topology_discovery_run_devices_device_id_fkey FOREIGN KEY (device_id) REFERENCES devices(id); END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'topology_discovery_run_devices' AND c.conname = 'topology_discovery_run_devices_run_id_fkey') THEN ALTER TABLE topology_discovery_run_devices ADD CONSTRAINT topology_discovery_run_devices_run_id_fkey FOREIGN KEY (run_id) REFERENCES topology_discovery_runs(id); END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'topology_edge_evidence' AND c.conname = 'topology_edge_evidence_edge_id_fkey') THEN ALTER TABLE topology_edge_evidence ADD CONSTRAINT topology_edge_evidence_edge_id_fkey FOREIGN KEY (edge_id) REFERENCES topology_edges(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'topology_edge_history' AND c.conname = 'topology_edge_history_edge_id_fkey') THEN ALTER TABLE topology_edge_history ADD CONSTRAINT topology_edge_history_edge_id_fkey FOREIGN KEY (edge_id) REFERENCES topology_edges(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'topology_group_members' AND c.conname = 'topology_group_members_group_id_fkey') THEN ALTER TABLE topology_group_members ADD CONSTRAINT topology_group_members_group_id_fkey FOREIGN KEY (group_id) REFERENCES topology_groups(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'topology_layouts' AND c.conname = 'topology_layouts_user_id_fkey') THEN ALTER TABLE topology_layouts ADD CONSTRAINT topology_layouts_user_id_fkey FOREIGN KEY (user_id) REFERENCES users(id); END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'topology_links' AND c.conname = 'topology_links_source_device_id_fkey') THEN ALTER TABLE topology_links ADD CONSTRAINT topology_links_source_device_id_fkey FOREIGN KEY (source_device_id) REFERENCES devices(id); END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'topology_links' AND c.conname = 'topology_links_source_interface_id_fkey') THEN ALTER TABLE topology_links ADD CONSTRAINT topology_links_source_interface_id_fkey FOREIGN KEY (source_interface_id) REFERENCES interfaces(id); END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'topology_links' AND c.conname = 'topology_links_target_device_id_fkey') THEN ALTER TABLE topology_links ADD CONSTRAINT topology_links_target_device_id_fkey FOREIGN KEY (target_device_id) REFERENCES devices(id); END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'topology_links' AND c.conname = 'topology_links_target_interface_id_fkey') THEN ALTER TABLE topology_links ADD CONSTRAINT topology_links_target_interface_id_fkey FOREIGN KEY (target_interface_id) REFERENCES interfaces(id); END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'topology_observations' AND c.conname = 'topology_observations_discovery_run_id_fkey') THEN ALTER TABLE topology_observations ADD CONSTRAINT topology_observations_discovery_run_id_fkey FOREIGN KEY (discovery_run_id) REFERENCES topology_discovery_runs(id); END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'topology_observations' AND c.conname = 'topology_observations_source_device_id_fkey') THEN ALTER TABLE topology_observations ADD CONSTRAINT topology_observations_source_device_id_fkey FOREIGN KEY (source_device_id) REFERENCES devices(id); END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'topology_observations' AND c.conname = 'topology_observations_target_device_id_fkey') THEN ALTER TABLE topology_observations ADD CONSTRAINT topology_observations_target_device_id_fkey FOREIGN KEY (target_device_id) REFERENCES devices(id); END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'user_resource_scopes' AND c.conname = 'user_resource_scopes_user_id_fkey') THEN ALTER TABLE user_resource_scopes ADD CONSTRAINT user_resource_scopes_user_id_fkey FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'vlans' AND c.conname = 'vlans_site_id_fkey') THEN ALTER TABLE vlans ADD CONSTRAINT vlans_site_id_fkey FOREIGN KEY (site_id) REFERENCES sites(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'vlans' AND c.conname = 'vlans_tenant_id_fkey') THEN ALTER TABLE vlans ADD CONSTRAINT vlans_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES tenants(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'vlans' AND c.conname = 'vlans_vlan_group_id_fkey') THEN ALTER TABLE vlans ADD CONSTRAINT vlans_vlan_group_id_fkey FOREIGN KEY (vlan_group_id) REFERENCES ipam_vlan_groups(id) ON DELETE SET NULL; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'vrfs' AND c.conname = 'vrfs_tenant_id_fkey') THEN ALTER TABLE vrfs ADD CONSTRAINT vrfs_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES tenants(id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'wan_service_circuit_members' AND c.conname = 'fk_wan_service_member_circuit_m0363') THEN ALTER TABLE wan_service_circuit_members ADD CONSTRAINT fk_wan_service_member_circuit_m0363 FOREIGN KEY (tenant_id, circuit_id) REFERENCES wan_links(tenant_id, id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'wan_service_circuit_members' AND c.conname = 'fk_wan_service_member_service_m0363') THEN ALTER TABLE wan_service_circuit_members ADD CONSTRAINT fk_wan_service_member_service_m0363 FOREIGN KEY (tenant_id, service_id) REFERENCES wan_services(tenant_id, id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'wan_service_configuration_history' AND c.conname = 'fk_wan_service_configuration_history_service_m0363') THEN ALTER TABLE wan_service_configuration_history ADD CONSTRAINT fk_wan_service_configuration_history_service_m0363 FOREIGN KEY (tenant_id, service_id) REFERENCES wan_services(tenant_id, id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'wan_service_endpoints' AND c.conname = 'fk_wan_service_endpoint_device_m0363') THEN ALTER TABLE wan_service_endpoints ADD CONSTRAINT fk_wan_service_endpoint_device_m0363 FOREIGN KEY (tenant_id, device_id) REFERENCES devices(tenant_id, id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'wan_service_endpoints' AND c.conname = 'fk_wan_service_endpoint_interface_m0363') THEN ALTER TABLE wan_service_endpoints ADD CONSTRAINT fk_wan_service_endpoint_interface_m0363 FOREIGN KEY (device_id, interface_id, if_index) REFERENCES interfaces(device_id, id, if_index) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'wan_service_endpoints' AND c.conname = 'fk_wan_service_endpoint_service_m0363') THEN ALTER TABLE wan_service_endpoints ADD CONSTRAINT fk_wan_service_endpoint_service_m0363 FOREIGN KEY (tenant_id, service_id) REFERENCES wan_services(tenant_id, id) ON DELETE CASCADE; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'wan_service_endpoints' AND c.conname = 'fk_wan_service_endpoint_site_m0363') THEN ALTER TABLE wan_service_endpoints ADD CONSTRAINT fk_wan_service_endpoint_site_m0363 FOREIGN KEY (tenant_id, site_id) REFERENCES sites(tenant_id, id) ON DELETE RESTRICT; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = 'wan_service_path_evidence' AND c.conname = 'fk_wan_service_evidence_service_m0363') THEN ALTER TABLE wan_service_path_evidence ADD CONSTRAINT fk_wan_service_evidence_service_m0363 FOREIGN KEY (tenant_id, service_id) REFERENCES wan_services(tenant_id, id) ON DELETE CASCADE; END IF;
END $$;

-- === 5. FUNCTIONS ===
CREATE OR REPLACE FUNCTION bump_locator_topology_generation()
 RETURNS trigger
 LANGUAGE plpgsql
AS $function$
        BEGIN
            INSERT INTO locator_dependency_generations
                (dependency_key, scope, generation, updated_at)
            VALUES ('topology:global', 'global', 1, clock_timestamp())
            ON CONFLICT (dependency_key) DO UPDATE
               SET generation = locator_dependency_generations.generation + 1,
                   updated_at = clock_timestamp();
            IF TG_OP = 'DELETE' THEN
                RETURN OLD;
            END IF;
            RETURN NEW;
        END;
        $function$;
CREATE OR REPLACE FUNCTION fn_sync_alert_events_delete()
 RETURNS trigger
 LANGUAGE plpgsql
AS $function$
            BEGIN
                DELETE FROM alarms WHERE id = OLD.id;
                RETURN OLD;
            END;
            $function$;
CREATE OR REPLACE FUNCTION fn_sync_alert_events_insert()
 RETURNS trigger
 LANGUAGE plpgsql
AS $function$
            BEGIN
                INSERT INTO alarms (id, device_id, severity, source, alarm_type, alarm_time, clear_time, status)
                VALUES (NEW.id, NEW.device_id, NEW.severity, NEW.source, NEW.title, NEW.created_at, NEW.resolved_at, NEW.workflow_status);
                RETURN NEW;
            END;
            $function$;
CREATE OR REPLACE FUNCTION fn_sync_alert_events_update()
 RETURNS trigger
 LANGUAGE plpgsql
AS $function$
            BEGIN
                UPDATE alarms SET
                    device_id = NEW.device_id,
                    severity = NEW.severity,
                    source = NEW.source,
                    alarm_type = NEW.title,
                    alarm_time = NEW.created_at,
                    clear_time = NEW.resolved_at,
                    status = NEW.workflow_status
                WHERE id = NEW.id;
                RETURN NEW;
            END;
            $function$;
CREATE OR REPLACE FUNCTION fn_sync_audit_events_insert()
 RETURNS trigger
 LANGUAGE plpgsql
AS $function$
            BEGIN
                INSERT INTO events (event_id, event_type, event_source, event_time, payload)
                VALUES (NEW.id, NEW.event_type, NEW.category, NEW.created_at, json_build_object(
                    'status', NEW.status,
                    'actor_username', NEW.actor_username,
                    'actor_role', NEW.actor_role,
                    'summary', NEW.summary
                )::text);
                RETURN NEW;
            END;
            $function$;
CREATE OR REPLACE FUNCTION fn_sync_config_snapshots_delete()
 RETURNS trigger
 LANGUAGE plpgsql
AS $function$
            BEGIN
                DELETE FROM config_backups WHERE id = OLD.id;
                RETURN OLD;
            END;
            $function$;
CREATE OR REPLACE FUNCTION fn_sync_config_snapshots_insert()
 RETURNS trigger
 LANGUAGE plpgsql
AS $function$
            BEGIN
                INSERT INTO config_backups (id, device_id, config_type, backup_time, file_path, config_hash)
                VALUES (NEW.id, NEW.device_id, 'running', NEW.timestamp, NEW.file_path, COALESCE(NEW.tag, ''));
                RETURN NEW;
            END;
            $function$;
CREATE OR REPLACE FUNCTION fn_sync_config_snapshots_update()
 RETURNS trigger
 LANGUAGE plpgsql
AS $function$
            BEGIN
                UPDATE config_backups SET
                    device_id = NEW.device_id,
                    backup_time = NEW.timestamp,
                    file_path = NEW.file_path,
                    config_hash = COALESCE(NEW.tag, '')
                WHERE id = NEW.id;
                RETURN NEW;
            END;
            $function$;
CREATE OR REPLACE FUNCTION fn_sync_jobs_insert()
 RETURNS trigger
 LANGUAGE plpgsql
AS $function$
            BEGIN
                INSERT INTO discovery_jobs (id, job_type, target, status, start_time, finish_time, result)
                VALUES (NEW.id, 'job', COALESCE(NEW.device_id, ''), NEW.status, NEW.created_at, NEW.created_at, json_build_object(
                    'task_name', NEW.task_name,
                    'output', NEW.output
                )::text);
                RETURN NEW;
            END;
            $function$;
CREATE OR REPLACE FUNCTION fn_sync_jobs_update()
 RETURNS trigger
 LANGUAGE plpgsql
AS $function$
            BEGIN
                UPDATE discovery_jobs SET
                    status = NEW.status,
                    result = json_build_object(
                        'task_name', NEW.task_name,
                        'output', NEW.output
                    )::text
                WHERE id = NEW.id;
                RETURN NEW;
            END;
            $function$;
CREATE OR REPLACE FUNCTION fn_sync_topo_runs_insert()
 RETURNS trigger
 LANGUAGE plpgsql
AS $function$
            BEGIN
                INSERT INTO discovery_jobs (id, job_type, target, status, start_time, finish_time, result)
                VALUES (NEW.id, 'discovery', NEW.scope, NEW.status, NEW.started_at, NEW.completed_at, NEW.summary_json);
                RETURN NEW;
            END;
            $function$;
CREATE OR REPLACE FUNCTION fn_sync_topo_runs_update()
 RETURNS trigger
 LANGUAGE plpgsql
AS $function$
            BEGIN
                UPDATE discovery_jobs SET
                    status = NEW.status,
                    finish_time = NEW.completed_at,
                    result = NEW.summary_json
                WHERE id = NEW.id;
                RETURN NEW;
            END;
            $function$;
CREATE OR REPLACE FUNCTION fn_telemetry_to_perf_metrics()
 RETURNS trigger
 LANGUAGE plpgsql
AS $function$
            BEGIN
                INSERT INTO performance_metrics (id, device_id, metric_name, metric_value, timestamp)
                VALUES (md5(random()::text), NEW.device_id, 'cpu_util', NEW.cpu_util, NEW.ts);
                INSERT INTO performance_metrics (id, device_id, metric_name, metric_value, timestamp)
                VALUES (md5(random()::text), NEW.device_id, 'mem_avail', NEW.mem_avail, NEW.ts);
                INSERT INTO performance_metrics (id, device_id, metric_name, metric_value, timestamp)
                VALUES (md5(random()::text), NEW.device_id, 'cpu_load', NEW.cpu_load, NEW.ts);
                INSERT INTO performance_metrics (id, device_id, metric_name, metric_value, timestamp)
                VALUES (md5(random()::text), NEW.device_id, 'disk_util', NEW.disk_util, NEW.ts);
                RETURN NEW;
            END;
            $function$;
CREATE OR REPLACE FUNCTION nexora_rag_acl_principals(raw text)
 RETURNS text[]
 LANGUAGE plpgsql
 IMMUTABLE
AS $function$
DECLARE
    parsed JSONB;
    result TEXT[] := ARRAY[]::TEXT[];
    entry RECORD;
    item JSONB;
    prefix TEXT;
    principal TEXT;
BEGIN
    IF raw IS NULL OR raw = '' THEN
        RETURN ARRAY['*'];
    END IF;
    BEGIN
        parsed := raw::jsonb;
    EXCEPTION WHEN others THEN
        RETURN ARRAY[]::TEXT[];
    END;
    IF jsonb_typeof(parsed) <> 'object' THEN
        RETURN ARRAY[]::TEXT[];
    END IF;
    IF parsed = '{}'::jsonb THEN
        RETURN ARRAY['*'];
    END IF;
    FOR entry IN SELECT e.key AS k, e.value AS v FROM jsonb_each(parsed) AS e LOOP
        prefix := CASE entry.k
            WHEN 'users' THEN 'u:'
            WHEN 'user_ids' THEN 'u:'
            WHEN 'roles' THEN 'r:'
            WHEN 'sites' THEN 's:'
            WHEN 'site_ids' THEN 's:'
            ELSE NULL
        END;
        CONTINUE WHEN prefix IS NULL;
        IF jsonb_typeof(entry.v) = 'array' THEN
            FOR item IN SELECT a.value FROM jsonb_array_elements(entry.v) AS a LOOP
                principal := btrim(item #>> '{}');
                IF principal IS NOT NULL AND principal <> '' THEN
                    result := array_append(result, prefix || principal);
                END IF;
            END LOOP;
        ELSIF jsonb_typeof(entry.v) <> 'null' THEN
            principal := btrim(entry.v #>> '{}');
            IF principal IS NOT NULL AND principal <> '' THEN
                result := array_append(result, prefix || principal);
            END IF;
        END IF;
    END LOOP;
    RETURN result;
END;
$function$;
CREATE OR REPLACE FUNCTION nexora_rag_acl_principals_sync()
 RETURNS trigger
 LANGUAGE plpgsql
AS $function$
BEGIN
    NEW.acl_principals := nexora_rag_acl_principals(NEW.acl_json::text);
    RETURN NEW;
END;
$function$;
CREATE OR REPLACE FUNCTION nexora_rag_chunk_search_tsv()
 RETURNS trigger
 LANGUAGE plpgsql
AS $function$
        BEGIN
            NEW.search_tsv := to_tsvector('simple', COALESCE(NEW.search_text, ''));
            RETURN NEW;
        END;
        $function$;
CREATE OR REPLACE FUNCTION prevent_incident_ticket_event_mutation()
 RETURNS trigger
 LANGUAGE plpgsql
AS $function$
        BEGIN
            RAISE EXCEPTION 'incident_ticket_events is append-only';
        END;
        $function$;
CREATE OR REPLACE FUNCTION prevent_itsm_event_mutation()
 RETURNS trigger
 LANGUAGE plpgsql
AS $function$
        BEGIN
            RAISE EXCEPTION 'ITSM event ledgers are append-only';
        END;
        $function$;
CREATE OR REPLACE FUNCTION prevent_itsm_published_version_mutation()
 RETURNS trigger
 LANGUAGE plpgsql
AS $function$
        BEGIN
            RAISE EXCEPTION 'published ITSM versions are immutable';
        END;
        $function$;
CREATE OR REPLACE FUNCTION prevent_scheduled_job_grant_snapshot_mutation()
 RETURNS trigger
 LANGUAGE plpgsql
AS $function$
        BEGIN
            IF TG_OP = 'DELETE' THEN
                RAISE EXCEPTION 'scheduled_job_authorization_grants are immutable audit records';
            END IF;
            IF ROW(
                NEW.grant_id, NEW.job_id, NEW.version, NEW.owner_id, NEW.tenant_id,
                NEW.template_version, NEW.manifest_hash, NEW.grant_json, NEW.valid_until,
                NEW.max_runs, NEW.max_targets, NEW.ticket_source_type, NEW.ticket_id,
                NEW.ticket_number, NEW.ticket_title, NEW.change_order_id,
                NEW.change_order_number, NEW.created_by_id, NEW.approved_by_id, NEW.created_at
            ) IS DISTINCT FROM ROW(
                OLD.grant_id, OLD.job_id, OLD.version, OLD.owner_id, OLD.tenant_id,
                OLD.template_version, OLD.manifest_hash, OLD.grant_json, OLD.valid_until,
                OLD.max_runs, OLD.max_targets, OLD.ticket_source_type, OLD.ticket_id,
                OLD.ticket_number, OLD.ticket_title, OLD.change_order_id,
                OLD.change_order_number, OLD.created_by_id, OLD.approved_by_id, OLD.created_at
            ) THEN
                RAISE EXCEPTION 'scheduled_job_authorization_grants snapshot fields are immutable';
            END IF;
            IF NEW.used_runs < OLD.used_runs OR NEW.used_runs > NEW.max_runs THEN
                RAISE EXCEPTION 'scheduled job grant usage must be monotonic and within quota';
            END IF;
            IF NEW.status IS DISTINCT FROM OLD.status
               AND NOT (OLD.status = 'active' AND NEW.status IN ('revoked', 'expired', 'exhausted', 'superseded')) THEN
                RAISE EXCEPTION 'scheduled job grant status cannot be reopened or moved backwards';
            END IF;
            RETURN NEW;
        END;
        $function$;
CREATE OR REPLACE FUNCTION prevent_scheduled_job_run_snapshot_mutation()
 RETURNS trigger
 LANGUAGE plpgsql
AS $function$
        BEGIN
            IF TG_OP = 'DELETE' THEN
                RAISE EXCEPTION 'scheduled_job_runs are immutable audit records';
            END IF;
            IF ROW(
                NEW.run_id, NEW.run_key, NEW.job_id, NEW.job_name, NEW.job_type,
                NEW.action_type, NEW.trigger_type, NEW.scheduled_for, NEW.grant_id,
                NEW.grant_version, NEW.snapshot_hash, NEW.ticket_source_type,
                NEW.ticket_id, NEW.ticket_number, NEW.ticket_title,
                NEW.change_order_id, NEW.change_order_number, NEW.owner_id,
                NEW.tenant_id, NEW.created_at
            ) IS DISTINCT FROM ROW(
                OLD.run_id, OLD.run_key, OLD.job_id, OLD.job_name, OLD.job_type,
                OLD.action_type, OLD.trigger_type, OLD.scheduled_for, OLD.grant_id,
                OLD.grant_version, OLD.snapshot_hash, OLD.ticket_source_type,
                OLD.ticket_id, OLD.ticket_number, OLD.ticket_title,
                OLD.change_order_id, OLD.change_order_number, OLD.owner_id,
                OLD.tenant_id, OLD.created_at
            ) THEN
                RAISE EXCEPTION 'scheduled job run snapshot fields are immutable';
            END IF;
            IF NEW.status IS DISTINCT FROM OLD.status AND NOT (
                (OLD.status = 'running' AND NEW.status IN ('succeeded', 'failed', 'partial_failure', 'unknown', 'denied', 'skipped'))
                OR (OLD.status = 'unknown' AND NEW.status IN ('succeeded', 'failed', 'partial_failure'))
            ) THEN
                RAISE EXCEPTION 'scheduled job run status transition is invalid';
            END IF;
            RETURN NEW;
        END;
        $function$;
CREATE OR REPLACE FUNCTION prevent_service_request_change_order_link_mutation()
 RETURNS trigger
 LANGUAGE plpgsql
AS $function$
        BEGIN
            RAISE EXCEPTION 'service request change-order links are append-only';
        END;
        $function$;

-- === 6. TRIGGERS ===
DROP TRIGGER IF EXISTS trg_ai_document_acl_principals ON ai_document;
CREATE TRIGGER trg_ai_document_acl_principals BEFORE INSERT OR UPDATE OF acl_json ON ai_document FOR EACH ROW EXECUTE FUNCTION nexora_rag_acl_principals_sync();
DROP TRIGGER IF EXISTS trg_ai_document_chunk_search_tsv ON ai_document_chunk;
CREATE TRIGGER trg_ai_document_chunk_search_tsv BEFORE INSERT OR UPDATE OF search_text ON ai_document_chunk FOR EACH ROW EXECUTE FUNCTION nexora_rag_chunk_search_tsv();
DROP TRIGGER IF EXISTS trg_sync_alert_events_delete ON alert_events;
CREATE TRIGGER trg_sync_alert_events_delete AFTER DELETE ON alert_events FOR EACH ROW EXECUTE FUNCTION fn_sync_alert_events_delete();
DROP TRIGGER IF EXISTS trg_sync_alert_events_insert ON alert_events;
CREATE TRIGGER trg_sync_alert_events_insert AFTER INSERT ON alert_events FOR EACH ROW EXECUTE FUNCTION fn_sync_alert_events_insert();
DROP TRIGGER IF EXISTS trg_sync_alert_events_update ON alert_events;
CREATE TRIGGER trg_sync_alert_events_update AFTER UPDATE ON alert_events FOR EACH ROW EXECUTE FUNCTION fn_sync_alert_events_update();
DROP TRIGGER IF EXISTS trg_sync_audit_events_insert ON audit_events;
CREATE TRIGGER trg_sync_audit_events_insert AFTER INSERT ON audit_events FOR EACH ROW EXECUTE FUNCTION fn_sync_audit_events_insert();
DROP TRIGGER IF EXISTS trg_sync_config_snapshots_delete ON config_snapshots;
CREATE TRIGGER trg_sync_config_snapshots_delete AFTER DELETE ON config_snapshots FOR EACH ROW EXECUTE FUNCTION fn_sync_config_snapshots_delete();
DROP TRIGGER IF EXISTS trg_sync_config_snapshots_insert ON config_snapshots;
CREATE TRIGGER trg_sync_config_snapshots_insert AFTER INSERT ON config_snapshots FOR EACH ROW EXECUTE FUNCTION fn_sync_config_snapshots_insert();
DROP TRIGGER IF EXISTS trg_sync_config_snapshots_update ON config_snapshots;
CREATE TRIGGER trg_sync_config_snapshots_update AFTER UPDATE ON config_snapshots FOR EACH ROW EXECUTE FUNCTION fn_sync_config_snapshots_update();
DROP TRIGGER IF EXISTS trg_telemetry_to_perf_metrics ON device_telemetry_samples;
CREATE TRIGGER trg_telemetry_to_perf_metrics AFTER INSERT ON device_telemetry_samples FOR EACH ROW EXECUTE FUNCTION fn_telemetry_to_perf_metrics();
DROP TRIGGER IF EXISTS trg_incident_ticket_events_append_only ON incident_ticket_events;
CREATE TRIGGER trg_incident_ticket_events_append_only BEFORE DELETE OR UPDATE ON incident_ticket_events FOR EACH ROW EXECUTE FUNCTION prevent_incident_ticket_event_mutation();
DROP TRIGGER IF EXISTS trg_sync_jobs_insert ON jobs;
CREATE TRIGGER trg_sync_jobs_insert AFTER INSERT ON jobs FOR EACH ROW EXECUTE FUNCTION fn_sync_jobs_insert();
DROP TRIGGER IF EXISTS trg_sync_jobs_update ON jobs;
CREATE TRIGGER trg_sync_jobs_update AFTER UPDATE ON jobs FOR EACH ROW EXECUTE FUNCTION fn_sync_jobs_update();
DROP TRIGGER IF EXISTS trg_scheduled_job_grant_snapshot_immutable ON scheduled_job_authorization_grants;
CREATE TRIGGER trg_scheduled_job_grant_snapshot_immutable BEFORE DELETE OR UPDATE ON scheduled_job_authorization_grants FOR EACH ROW EXECUTE FUNCTION prevent_scheduled_job_grant_snapshot_mutation();
DROP TRIGGER IF EXISTS trg_scheduled_job_run_snapshot_immutable ON scheduled_job_runs;
CREATE TRIGGER trg_scheduled_job_run_snapshot_immutable BEFORE DELETE OR UPDATE ON scheduled_job_runs FOR EACH ROW EXECUTE FUNCTION prevent_scheduled_job_run_snapshot_mutation();
DROP TRIGGER IF EXISTS trg_service_catalog_versions_immutable ON service_catalog_versions;
CREATE TRIGGER trg_service_catalog_versions_immutable BEFORE DELETE OR UPDATE ON service_catalog_versions FOR EACH ROW EXECUTE FUNCTION prevent_itsm_published_version_mutation();
DROP TRIGGER IF EXISTS trg_service_request_change_order_links_append_only ON service_request_change_order_links;
CREATE TRIGGER trg_service_request_change_order_links_append_only BEFORE DELETE OR UPDATE ON service_request_change_order_links FOR EACH ROW EXECUTE FUNCTION prevent_service_request_change_order_link_mutation();
DROP TRIGGER IF EXISTS trg_service_request_events_append_only ON service_request_events;
CREATE TRIGGER trg_service_request_events_append_only BEFORE DELETE OR UPDATE ON service_request_events FOR EACH ROW EXECUTE FUNCTION prevent_itsm_event_mutation();
DROP TRIGGER IF EXISTS trg_ticket_notification_attempts_append_only ON ticket_notification_attempts;
CREATE TRIGGER trg_ticket_notification_attempts_append_only BEFORE DELETE OR UPDATE ON ticket_notification_attempts FOR EACH ROW EXECUTE FUNCTION prevent_itsm_event_mutation();
DROP TRIGGER IF EXISTS trg_ticket_sla_events_append_only ON ticket_sla_events;
CREATE TRIGGER trg_ticket_sla_events_append_only BEFORE DELETE OR UPDATE ON ticket_sla_events FOR EACH ROW EXECUTE FUNCTION prevent_itsm_event_mutation();
DROP TRIGGER IF EXISTS trg_ticket_sla_policy_versions_immutable ON ticket_sla_policy_versions;
CREATE TRIGGER trg_ticket_sla_policy_versions_immutable BEFORE DELETE OR UPDATE ON ticket_sla_policy_versions FOR EACH ROW EXECUTE FUNCTION prevent_itsm_published_version_mutation();
DROP TRIGGER IF EXISTS trg_ticket_work_calendar_versions_immutable ON ticket_work_calendar_versions;
CREATE TRIGGER trg_ticket_work_calendar_versions_immutable BEFORE DELETE OR UPDATE ON ticket_work_calendar_versions FOR EACH ROW EXECUTE FUNCTION prevent_itsm_published_version_mutation();
DROP TRIGGER IF EXISTS trg_sync_topo_runs_insert ON topology_discovery_runs;
CREATE TRIGGER trg_sync_topo_runs_insert AFTER INSERT ON topology_discovery_runs FOR EACH ROW EXECUTE FUNCTION fn_sync_topo_runs_insert();
DROP TRIGGER IF EXISTS trg_sync_topo_runs_update ON topology_discovery_runs;
CREATE TRIGGER trg_sync_topo_runs_update AFTER UPDATE ON topology_discovery_runs FOR EACH ROW EXECUTE FUNCTION fn_sync_topo_runs_update();
DROP TRIGGER IF EXISTS trg_locator_topology_generation ON topology_links;
CREATE TRIGGER trg_locator_topology_generation AFTER INSERT OR DELETE OR UPDATE ON topology_links FOR EACH ROW EXECUTE FUNCTION bump_locator_topology_generation();

-- === 7. HIGH-IMPACT HOT-QUERY INDEXES ===
CREATE INDEX IF NOT EXISTS ix_perf_devices_tenant_status ON devices USING btree (tenant_id, status);
CREATE INDEX IF NOT EXISTS ix_perf_devices_site_status ON devices USING btree (site_id, status);
CREATE INDEX IF NOT EXISTS ix_perf_devices_hostname_trgm ON devices USING gin (hostname gin_trgm_ops);
CREATE INDEX IF NOT EXISTS ix_perf_devices_ip_trgm ON devices USING gin (ip_address gin_trgm_ops);
CREATE INDEX IF NOT EXISTS ix_perf_devices_sn_trgm ON devices USING gin (sn gin_trgm_ops);
CREATE INDEX IF NOT EXISTS ix_perf_devices_model_trgm ON devices USING gin (model gin_trgm_ops);
CREATE INDEX IF NOT EXISTS ix_perf_physical_assets_type_status ON physical_assets USING btree (asset_type, status);
CREATE INDEX IF NOT EXISTS ix_perf_physical_assets_site_rack ON physical_assets USING btree (site_id, rack_id);
CREATE INDEX IF NOT EXISTS ix_perf_physical_assets_hostname_trgm ON physical_assets USING gin (hostname gin_trgm_ops);
CREATE INDEX IF NOT EXISTS ix_perf_physical_assets_mgmt_ip_trgm ON physical_assets USING gin (management_ip gin_trgm_ops);
CREATE INDEX IF NOT EXISTS ix_perf_physical_assets_serial_trgm ON physical_assets USING gin (serial_number gin_trgm_ops);
CREATE INDEX IF NOT EXISTS ix_perf_physical_assets_tag_trgm ON physical_assets USING gin (asset_tag gin_trgm_ops);
CREATE INDEX IF NOT EXISTS ix_perf_cmdb_intf_obs_device_oper ON cmdb_device_interface_observations USING btree (device_id, oper_status);
CREATE INDEX IF NOT EXISTS ix_perf_cmdb_intf_obs_ip ON cmdb_device_interface_observations USING btree (ip_address) WHERE (ip_address IS NOT NULL AND ip_address <> '');
CREATE INDEX IF NOT EXISTS ix_perf_cmdb_intf_addr_obs_ip_gist ON cmdb_device_interface_address_observations USING gist (ip_address inet_ops);
CREATE INDEX IF NOT EXISTS ix_perf_cmdb_intf_addr_obs_ip ON cmdb_device_interface_address_observations USING btree (ip_address);
CREATE INDEX IF NOT EXISTS ix_perf_interfaces_name_trgm ON interfaces USING gin (interface_name gin_trgm_ops);
CREATE INDEX IF NOT EXISTS ix_perf_interfaces_vrf ON interfaces USING btree (vrf_id) WHERE (vrf_id IS NOT NULL);
CREATE INDEX IF NOT EXISTS ix_perf_interfaces_device_name_lower ON interfaces USING btree (device_id, lower(btrim(interface_name)));
CREATE INDEX IF NOT EXISTS ix_perf_prefixes_tenant_space_status ON prefixes USING btree (tenant_id, address_space_id, status);
CREATE INDEX IF NOT EXISTS ix_perf_prefixes_parent ON prefixes USING btree (parent_prefix_id) WHERE (parent_prefix_id IS NOT NULL);
CREATE INDEX IF NOT EXISTS ix_perf_prefixes_prefix_trgm ON prefixes USING gin (prefix gin_trgm_ops);
CREATE INDEX IF NOT EXISTS ix_perf_prefixes_name_trgm ON prefixes USING gin (name gin_trgm_ops);
CREATE INDEX IF NOT EXISTS ix_perf_ip_addresses_inet_gist ON ip_addresses USING gist (address_inet inet_ops);
CREATE INDEX IF NOT EXISTS ix_perf_ip_addresses_space_status_inet ON ip_addresses USING btree (address_space_id, status, address_inet);
CREATE INDEX IF NOT EXISTS ix_perf_ip_addresses_dev_iface ON ip_addresses USING btree (device_id, interface_name) WHERE (device_id IS NOT NULL AND interface_name IS NOT NULL);
CREATE INDEX IF NOT EXISTS ix_perf_ip_addresses_address_trgm ON ip_addresses USING gin (address gin_trgm_ops);
CREATE INDEX IF NOT EXISTS ix_perf_ip_addresses_address_order ON ip_addresses USING btree (address);
CREATE INDEX IF NOT EXISTS ix_perf_ip_addresses_mac ON ip_addresses USING btree (mac_address) WHERE (mac_address IS NOT NULL AND mac_address <> '');
CREATE INDEX IF NOT EXISTS ix_perf_ip_addresses_hostname_trgm ON ip_addresses USING gin (hostname gin_trgm_ops);
CREATE INDEX IF NOT EXISTS ix_perf_ipam_ep_obs_ip_gist ON ipam_current_endpoint_observations USING gist (ip_address inet_ops);
CREATE INDEX IF NOT EXISTS ix_perf_ipam_ep_obs_mac_time ON ipam_current_endpoint_observations USING btree (mac_address, observed_at DESC);
CREATE INDEX IF NOT EXISTS ix_perf_ipam_ep_obs_dev_gen ON ipam_current_endpoint_observations USING btree (source_device_id, generation);
CREATE INDEX IF NOT EXISTS ix_perf_ipam_fdb_obs_dev_gen ON ipam_current_fdb_observations USING btree (source_device_id, generation);
CREATE INDEX IF NOT EXISTS ix_perf_arp_table_ip ON arp_table USING btree (ip_address);
CREATE INDEX IF NOT EXISTS ix_perf_arp_table_mac_device ON arp_table USING btree (mac_address, device_id);
CREATE INDEX IF NOT EXISTS ix_perf_mac_table_mac_dev_vlan ON mac_table USING btree (mac_address, device_id, vlan_id);
CREATE INDEX IF NOT EXISTS ix_perf_mac_table_dev_intf ON mac_table USING btree (device_id, interface_name);
CREATE INDEX IF NOT EXISTS ix_perf_locator_obs_ip_time ON locator_observations USING btree (target_ip, collected_at DESC);
CREATE INDEX IF NOT EXISTS ix_perf_locator_obs_mac_time ON locator_observations USING btree (target_mac, collected_at DESC);
CREATE INDEX IF NOT EXISTS ix_perf_alert_events_active ON alert_events USING btree (workflow_status, severity, created_at DESC) WHERE (resolved_at IS NULL);
CREATE INDEX IF NOT EXISTS ix_perf_alert_events_device_status_time ON alert_events USING btree (device_id, workflow_status, created_at DESC);
CREATE INDEX IF NOT EXISTS ix_perf_audit_events_category_time ON audit_events USING btree (category, created_at DESC);
CREATE INDEX IF NOT EXISTS ix_perf_audit_events_actor_time ON audit_events USING btree (actor_username, created_at DESC);
CREATE INDEX IF NOT EXISTS ix_perf_topology_links_src_status ON topology_links USING btree (source_device_id, status);
CREATE INDEX IF NOT EXISTS ix_perf_topology_links_tgt_status ON topology_links USING btree (target_device_id, status);
CREATE INDEX IF NOT EXISTS ix_perf_rack_devices_rack_u_height ON rack_devices USING btree (rack_id, start_u, height_u);
CREATE INDEX IF NOT EXISTS ix_perf_perf_metrics_dev_name_ts ON performance_metrics USING btree (device_id, metric_name, "timestamp" DESC);
CREATE INDEX IF NOT EXISTS ix_perf_intf_telemetry_raw_dev_intf_ts_desc ON interface_telemetry_raw USING btree (device_id, interface_name, ts DESC);
CREATE INDEX IF NOT EXISTS ix_perf_alert_events_title_trgm ON alert_events USING gin (title gin_trgm_ops);
CREATE INDEX IF NOT EXISTS ix_perf_alert_events_dedupe_trgm ON alert_events USING gin (dedupe_key gin_trgm_ops);
CREATE INDEX IF NOT EXISTS ix_perf_snmp_mib_nodes_oid_pattern ON snmp_mib_nodes USING btree (oid text_pattern_ops);
CREATE INDEX IF NOT EXISTS ix_perf_alert_events_dedupe_pattern ON alert_events USING btree (dedupe_key text_pattern_ops);
CREATE INDEX IF NOT EXISTS ix_perf_alert_outbox_delivery_key_pattern ON alert_delivery_outbox USING btree (delivery_key text_pattern_ops);
CREATE INDEX IF NOT EXISTS ix_perf_devices_lower_hostname_pattern ON devices USING btree (lower(hostname) text_pattern_ops);
CREATE INDEX IF NOT EXISTS ix_change_orders_tenant_created_id ON change_orders USING btree (tenant_id, created_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS ix_change_orders_requester_id ON change_orders USING btree (requester_id);
CREATE INDEX IF NOT EXISTS ix_change_orders_assigned_reviewers ON change_orders USING btree (status, assigned_initial_reviewer_username, assigned_final_approver_username);
CREATE INDEX IF NOT EXISTS ix_audit_events_category_target_time ON audit_events USING btree (category, target_id, created_at ASC, id ASC);
