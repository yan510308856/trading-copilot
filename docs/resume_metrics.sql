-- From repo root, frozen snapshots only (no pending WAL). No writes to either database.
-- sqlite3 -bail -header :memory: < docs/resume_metrics.sql
ATTACH 'file:data/m4.sqlite3?mode=ro&immutable=1' AS m;
ATTACH 'file:data/copilot.sqlite3?mode=ro&immutable=1' AS ledger;
CREATE TEMP VIEW items AS
SELECT i.*, j.model_provider||'_'||j.strategy_mode arm, j.status job_status,j.repair_retries_used retries,
       CASE WHEN substr(eval_run_id,15,2)='05' THEN 'first' ELSE 'retest' END phase
FROM m.eval_run_items i JOIN m.review_jobs j ON j.id=i.review_job_id
WHERE json_extract(scores_json,'$.reused') IS NULL;
CREATE TEMP VIEW stages AS
SELECT phase,arm,eval_case_id,job_status,retries,o.job_id,o.stage,o.seq_no,o.validation_status v,
       json_extract(o.validation_errors_json,'$[0]') err
FROM items i JOIN m.review_stage_outputs o ON o.job_id=i.review_job_id
WHERE stage!='stage2b' AND NOT(stage='stage1' AND json_extract(scores_json,'$.blind_source') IS NOT NULL);

-- Only M4 requests referenced by original evaluation items. Ledger job_id is null.
CREATE TEMP VIEW calls AS
SELECT i.phase,i.arm,i.review_job_id,i.eval_case_id,c.call_id,c.purpose,c.status,
       c.actual_micro_usd,c.actual_input_tokens,c.estimated_input_tokens,c.model_provider,
       c.eval_run_id,c.created_at,c.settled_at
FROM items i JOIN json_each(i.scores_json,'$.call_ids') k
JOIN ledger.llm_calls c ON c.call_id=k.value AND c.eval_run_id=i.eval_run_id;
SELECT count(*) requests,count(DISTINCT call_id) unique_calls,sum(actual_micro_usd) total_micro FROM calls;

WITH summary AS (
 SELECT phase,arm,sum(seq_no=1) n,sum(v='passed') passed,sum(seq_no=1 AND err IS NOT NULL) blocked,
        sum(v='repaired_passed') saved,sum(seq_no=2 AND v='failed_needs_manual') failed_again,
        sum(v='failed_needs_manual') manual,count(DISTINCT CASE WHEN err IS NOT NULL THEN job_id END) affected_jobs,
        sum(v='repaired_passed' AND job_status='completed') saved_completed
 FROM stages GROUP BY phase,arm
), requests AS (
 SELECT phase,arm,count(*) n_calls,sum(purpose='repair_retry') repairs,
        sum(purpose='repair_retry' AND settled_at IS NULL) unsettled
 FROM calls GROUP BY phase,arm
)
SELECT *,round(100.0*passed/n,1) pass_pct,round(100.0*saved/repairs,1) saved_pct
FROM summary JOIN requests USING(phase,arm);

-- Count primary errors once per rejected output. Include retry errors separately.
SELECT phase,arm,seq_no,
 sum(substr(err,1,1)='[') schema_errors,sum(err LIKE 'references:%') bad_version,
 sum(err LIKE 'components: invalid%') bad_bar,sum(err LIKE 'components:% range %') price_range,
 sum(err LIKE 'entry: require%') target_bar,sum(err LIKE 'invalid:%') invalidation_price,
 sum(err LIKE 'pattern_verdict:%') verdict_change,count(*) total
FROM stages WHERE err IS NOT NULL GROUP BY phase,arm,seq_no;

SELECT phase,arm,count(*) settled,
 sum(actual_input_tokens <= min(json_extract(config_json,'$.lineage.limits.max_input_tokens'),
     estimated_input_tokens * json_extract(config_json,'$.lineage.models.'||model_provider||'.tokenizer_safety_factor'))) safe
FROM calls JOIN m.eval_runs r ON r.id=eval_run_id WHERE calls.status='settled' GROUP BY phase,arm;

-- Fixed rows in the strategy report point to the original model run.
CREATE TEMP VIEW strategy AS
SELECT i.eval_case_id,i.variant_label arm,j.id job,j.status,i.latency_ms,i.tool_calls_count,j.repair_retries_used
FROM m.eval_run_items i JOIN m.review_jobs j ON j.id=i.review_job_id
WHERE i.eval_run_id LIKE '%d186ad639c0b4f7aaa465bc92f1083a0';
WITH ranked AS (
 SELECT arm,scope,latency_ms,row_number() OVER w pos,count(*) OVER (PARTITION BY arm,scope) n
 FROM strategy CROSS JOIN (SELECT 'all' scope UNION ALL SELECT 'completed')
 WHERE scope='all' OR status='completed'
 WINDOW w AS (PARTITION BY arm,scope ORDER BY latency_ms)
)
SELECT arm,scope,n,avg(CASE WHEN pos IN ((n+1)/2,(n+2)/2) THEN latency_ms END) median_ms,
 round(avg(latency_ms),2) mean_ms,max(CASE WHEN pos=(95*n+99)/100 THEN latency_ms END) p95_ms,max(latency_ms) max_ms
FROM ranked GROUP BY arm,scope;
WITH slow AS (SELECT * FROM strategy WHERE arm='deepseek_fixed' ORDER BY latency_ms DESC LIMIT 3)
SELECT s.eval_case_id,s.latency_ms,s.repair_retries_used,s.tool_calls_count,
 (SELECT sum(t.latency_ms) FROM m.tool_invocations t WHERE t.job_id=s.job) tool_ms,
 c.purpose,c.created_at,c.settled_at,
 (strftime('%s',substr(c.settled_at,1,19))-strftime('%s',substr(c.created_at,1,19)))*1000
 + (substr(c.settled_at,21,6)-substr(c.created_at,21,6))/1000.0 call_ms
FROM slow s JOIN calls c ON c.review_job_id=s.job ORDER BY s.latency_ms DESC,c.created_at;

SELECT arm,sum(cost_micro_usd) micro,sum(job_status='completed') completed,sum(outcome_bucket='scored') scored,
 round(sum(cost_micro_usd)*1e-6/sum(job_status='completed'),7) usd_completed,
 round(sum(cost_micro_usd)*1e-6/sum(outcome_bucket='scored'),7) usd_scored
FROM items WHERE phase='retest' AND variant_label=arm GROUP BY arm;

-- Cross-check retries and the two unusual first-attempt manual flags.
SELECT phase,arm,sum(retries) retry_counter,count(*) jobs,
 sum(json_extract(scores_json,'$.blind_source') IS NOT NULL) seeded,
 sum(json_extract(scores_json,'$.reason')='failed_needs_manual') manual_reason
FROM items GROUP BY phase,arm;
SELECT s.phase,s.arm,s.eval_case_id,s.stage,s.seq_no,s.v,json_extract(i.scores_json,'$.reason') reason
FROM stages s JOIN items i ON i.review_job_id=s.job_id
WHERE s.job_id IN (SELECT job_id FROM stages WHERE seq_no=1 AND v='failed_needs_manual')
ORDER BY s.job_id,s.stage,s.seq_no;
SELECT phase,arm,count(*) actual_rejections,sum(err LIKE '%pending_close%' OR err LIKE '%pending_final_data%') pending_errors,
 sum(err LIKE 'conditions:%') missing_conditions
FROM stages WHERE err IS NOT NULL GROUP BY phase,arm;
SELECT json_extract(k.value,'$.status') model_status,count(*) n
FROM m.review_stage_outputs o, json_each(coalesce(json_extract(o.raw_output_json,'$.payload.conditions'),
 json_extract(o.raw_output_json,'$.conditions'))) k
WHERE o.validation_errors_json LIKE '%invalid: %expected met%' AND json_extract(k.value,'$.condition_id')='invalid'
GROUP BY 1;
