// MongoDB Phase 0 Initialization Script
// Target database: trend_scout (or MONGO_INITDB_DATABASE)

const dbName = process.env.MONGO_INITDB_DATABASE || "trend_scout";
const appDb = db.getSiblingDB(dbName);

function ensureCollection(name, validator) {
  const existing = appDb.getCollectionNames();
  if (!existing.includes(name)) {
    const options = validator
      ? {
          validator: validator,
          validationLevel: "moderate",
          validationAction: "error",
        }
      : {};
    appDb.createCollection(name, options);
    print(`[init] Created collection: ${name}`);
  } else if (validator) {
    appDb.runCommand({
      collMod: name,
      validator: validator,
      validationLevel: "moderate",
      validationAction: "error",
    });
    print(`[init] Updated validator for collection: ${name}`);
  }
}

// 1. seeds: 시드 키워드/해시태그/채널 및 Phase 4 적중률 통계
ensureCollection("seeds", {
  $jsonSchema: {
    bsonType: "object",
    required: ["platform", "seed_type", "value", "active"],
    properties: {
      platform: { enum: ["youtube", "tiktok", "instagram"] },
      seed_type: { enum: ["keyword", "hashtag", "channel"] },
      value: { bsonType: "string", minLength: 1 },
      active: { bsonType: "bool" },
    },
  },
});
appDb.seeds.createIndex(
  { platform: 1, seed_type: 1, value: 1 },
  { unique: true, name: "uq_seed" }
);
appDb.seeds.createIndex({ active: 1, platform: 1 }, { name: "idx_seeds_active" });

// 2. raw_videos: 플랫폼 원본 데이터 + 최신 지표 + 1차 필터 결과 (재분석 원본)
ensureCollection("raw_videos", {
  $jsonSchema: {
    bsonType: "object",
    required: ["platform", "platform_video_id", "url", "first_seen_at", "last_seen_at"],
    properties: {
      platform: { enum: ["youtube", "tiktok", "instagram"] },
      platform_video_id: { bsonType: "string", minLength: 1 },
      url: { bsonType: "string", minLength: 1 },
      first_seen_at: { bsonType: "date" },
      last_seen_at: { bsonType: "date" },
    },
  },
});
appDb.raw_videos.createIndex(
  { platform: 1, platform_video_id: 1 },
  { unique: true, name: "uq_raw_video" }
);
appDb.raw_videos.createIndex({ first_seen_at: -1 }, { name: "idx_raw_first_seen" });
appDb.raw_videos.createIndex({ published_at: -1 }, { name: "idx_raw_published" });
appDb.raw_videos.createIndex(
  { "filter_status.passed": 1, last_seen_at: -1 },
  { name: "idx_raw_filter_passed" }
);

// 3. video_metric_snapshots: 일별 지표 스냅샷 (조회수 증분 Δ 계산용, 30일 후 자동 만료)
ensureCollection("video_metric_snapshots", {
  $jsonSchema: {
    bsonType: "object",
    required: ["platform", "platform_video_id", "captured_date", "captured_at"],
    properties: {
      platform: { enum: ["youtube", "tiktok", "instagram"] },
      platform_video_id: { bsonType: "string", minLength: 1 },
      captured_date: { bsonType: "string", pattern: "^\\d{4}-\\d{2}-\\d{2}$" },
      captured_at: { bsonType: "date" },
    },
  },
});
appDb.video_metric_snapshots.createIndex(
  { platform: 1, platform_video_id: 1, captured_date: 1 },
  { unique: true, name: "uq_metric_snapshot_daily" }
);
appDb.video_metric_snapshots.createIndex(
  { captured_at: 1 },
  { expireAfterSeconds: 2592000, name: "ttl_snapshots_30d" }
);

// 4. llm_analyses: 프롬프트 버전별 AI 추출 결과 (동일 버전 재실행 시 과금 0건 보장)
ensureCollection("llm_analyses", {
  $jsonSchema: {
    bsonType: "object",
    required: ["platform", "platform_video_id", "prompt_version", "status", "analyzed_at"],
    properties: {
      platform: { enum: ["youtube", "tiktok", "instagram"] },
      platform_video_id: { bsonType: "string", minLength: 1 },
      prompt_version: { bsonType: "string", minLength: 1 },
      status: { enum: ["success", "skipped_non_physical", "failed"] },
      analyzed_at: { bsonType: "date" },
    },
  },
});
appDb.llm_analyses.createIndex(
  { platform: 1, platform_video_id: 1, prompt_version: 1 },
  { unique: true, name: "uq_llm_analysis_version" }
);
appDb.llm_analyses.createIndex(
  { is_physical_product: 1, analyzed_at: -1 },
  { name: "idx_llm_physical_recent" }
);

// 5. market_checks: Phase 3 국내 쇼핑몰 검색(빈집/가격대) 결과
ensureCollection("market_checks", {
  $jsonSchema: {
    bsonType: "object",
    required: ["platform", "platform_video_id", "check_date", "checked_at"],
    properties: {
      platform: { enum: ["youtube", "tiktok", "instagram"] },
      platform_video_id: { bsonType: "string", minLength: 1 },
      check_date: { bsonType: "string", pattern: "^\\d{4}-\\d{2}-\\d{2}$" },
      checked_at: { bsonType: "date" },
    },
  },
});
appDb.market_checks.createIndex(
  { platform: 1, platform_video_id: 1, check_date: 1 },
  { unique: true, name: "uq_market_check_daily" }
);

// 6. product_decisions: 상품 단위 중복 추천 쿨다운 + Phase 4 소싱 피드백 루프
ensureCollection("product_decisions", {
  $jsonSchema: {
    bsonType: "object",
    required: ["normalized_product_key", "decision", "last_recommended_at"],
    properties: {
      normalized_product_key: { bsonType: "string", minLength: 1 },
      decision: { enum: ["pending", "adopted", "hold", "rejected"] },
      last_recommended_at: { bsonType: "date" },
    },
  },
});
appDb.product_decisions.createIndex(
  { normalized_product_key: 1 },
  { unique: true, name: "uq_product_decision_key" }
);
appDb.product_decisions.createIndex(
  { decision: 1, last_recommended_at: -1 },
  { name: "idx_product_decision_status" }
);

// 7. daily_reports: 텔레그램 등 일일 리포트 발송 이력
ensureCollection("daily_reports", {
  $jsonSchema: {
    bsonType: "object",
    required: ["report_date", "channel", "status"],
    properties: {
      report_date: { bsonType: "string", pattern: "^\\d{4}-\\d{2}-\\d{2}$" },
      channel: { enum: ["telegram", "console", "web"] },
      status: { enum: ["pending", "sent", "failed"] },
    },
  },
});
appDb.daily_reports.createIndex(
  { report_date: 1, channel: 1 },
  { unique: true, name: "uq_daily_report" }
);

// 8. batch_runs: 배치 실행 이력 및 단계별 건수/비용 추적
ensureCollection("batch_runs", {
  $jsonSchema: {
    bsonType: "object",
    required: ["run_id", "job_name", "started_at", "status"],
    properties: {
      run_id: { bsonType: "string", minLength: 1 },
      job_name: { bsonType: "string", minLength: 1 },
      started_at: { bsonType: "date" },
      status: { enum: ["running", "completed", "aborted_budget", "failed"] },
    },
  },
});
appDb.batch_runs.createIndex({ run_id: 1 }, { unique: true, name: "uq_batch_run_id" });
appDb.batch_runs.createIndex({ started_at: -1 }, { name: "idx_batch_started_at" });

// 9. daily_cost_ledger: 일일 수집/LLM 호출 및 비용 상한(비용 차단기)
ensureCollection("daily_cost_ledger", {
  $jsonSchema: {
    bsonType: "object",
    required: ["date_kst", "limits", "usage", "circuit_tripped"],
    properties: {
      date_kst: { bsonType: "string", pattern: "^\\d{4}-\\d{2}-\\d{2}$" },
      circuit_tripped: { bsonType: "bool" },
    },
  },
});
appDb.daily_cost_ledger.createIndex(
  { date_kst: 1 },
  { unique: true, name: "uq_daily_cost_date" }
);

print(`[init] MongoDB Phase 0 initialization complete for database: ${dbName}`);
