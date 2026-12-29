// Node 23.6+ strips erasable TypeScript directly; no compiler API or dependency needed.
const assert = require('node:assert/strict');
const {
  automaticBlocker,
  approvalFingerprint,
  batchApprovalFresh,
  filledValue,
  isSalaryExpectationField,
  companyConcurrencyKey,
  runWithConcurrency,
  estimateBulkSeconds,
} = require('../frontend/lib/bulk.ts');
assert.equal(isSalaryExpectationField({ label: 'What are your salary expectations?', help_text: null, normalized_intent: 'unknown' }), true);
assert.equal(isSalaryExpectationField({ label: 'Expected compensation', help_text: null, normalized_intent: 'unknown' }), true);
assert.equal(isSalaryExpectationField({ label: 'Expected CTC (INR)', help_text: null, normalized_intent: 'unknown' }), true);
assert.equal(isSalaryExpectationField({ label: 'Desired pay', help_text: null, normalized_intent: 'unknown' }), true);
assert.equal(isSalaryExpectationField({ label: 'Additional details', help_text: 'Please share your expected pay range', normalized_intent: 'unknown' }), true);
assert.equal(isSalaryExpectationField({ label: 'LinkedIn URL', help_text: null, normalized_intent: 'linkedin_url' }), false);
assert.equal(isSalaryExpectationField({ label: 'Work authorization', help_text: null, normalized_intent: 'work_authorization_status' }), false);
const ready = { id: 'application', job: { id: 'job', title: 'Engineer', company: 'Synthetic Company' }, application_url: 'https://employer.invalid', resume_id: 'resume', profile_version: 3,
  status: 'ready_for_review', manual_submission_required: false, missing_fields: [],
  fields: [{ field_key: 'name', label: 'Name', input_type: 'text', required: true, options: [],
    value: 'Synthetic Candidate', value_source: 'profile', user_confirmed: true }] };
assert.equal(automaticBlocker(ready), null);
assert.ok(automaticBlocker({ ...ready, manual_submission_required: true }));
assert.ok(automaticBlocker({ ...ready, manual_submission_required: undefined }));
assert.ok(automaticBlocker({ ...ready, status: 'submitted' }));
assert.ok(automaticBlocker({ ...ready, fields: [{ ...ready.fields[0], user_confirmed: false, value_source: 'ai_profile' }] }));
assert.ok(automaticBlocker({ ...ready, fields: [{ ...ready.fields[0], input_type: 'checkbox', value: false }] }));
for (const change of [{ id: 'other-application' }, { job: { ...ready.job, title: 'Changed role' } }, { job: { ...ready.job, company: 'Changed employer' } }, { resume_id: 'other' }, { profile_version: 4 }, { application_url: 'https://other.invalid' },
  { fields: [{ ...ready.fields[0], value: 'Changed Candidate' }] },
  { fields: [{ ...ready.fields[0], label: 'Changed employer question' }] }]) {
  assert.notEqual(approvalFingerprint(ready), approvalFingerprint({ ...ready, ...change }));
}
assert.equal(approvalFingerprint(ready), approvalFingerprint({ ...ready, review_token: 'a'.repeat(64), revision: 10 }));
assert.equal(batchApprovalFresh(1000, 1000 + 15 * 60 * 1000), true);
assert.equal(batchApprovalFresh(1000, 1000 + 15 * 60 * 1000 + 1), false);
assert.equal(batchApprovalFresh(1000, 999), false);
assert.equal(filledValue({ value: false }), 'No');
assert.equal(filledValue({ value: 'resume', input_type: 'file' }), 'Stored original resume');
assert.equal(filledValue({ value: 'us', input_type: 'select', options: [{ value: 'us', label: 'United States' }] }), 'United States');

// Phase 4: companyConcurrencyKey, estimateBulkSeconds, and runWithConcurrency checks.
assert.equal(
  companyConcurrencyKey({ id: '1', company: '1Password Inc.', application_url: 'https://jobs.ashbyhq.com/1Password/abc/application' }),
  'ashby:1password',
);
assert.equal(
  companyConcurrencyKey({ id: '2', company: '  Acme   Corp  ', application_url: 'https://acme.example/jobs/2' }),
  'company:acme corp',
);
assert.equal(
  companyConcurrencyKey({ id: '3', company: '  ', application_url: 'https://boards.example/3' }),
  'host:boards.example',
);
assert.equal(
  companyConcurrencyKey({ id: '4', company: '', application_url: null, job_url: null }),
  'job:4',
);
assert.equal(estimateBulkSeconds(10, 'review'), 10);
assert.equal(estimateBulkSeconds(10, 'automatic'), 40);

(async () => {
  // Verify <= concurrency total, <= 1 per company, and no head-of-line blocking:
  // [A1, A2, B1, C1] with concurrency 3 must start A1, B1, C1 concurrently (not stall on A2).
  const items = [
    { id: 'A1', company: 'Alpha' },
    { id: 'A2', company: 'Alpha' },
    { id: 'B1', company: 'Beta' },
    { id: 'C1', company: 'Gamma' },
  ];
  let activeTotal = 0;
  let maxTotal = 0;
  const activeByCompany = new Map();
  let maxPerCompany = 0;
  const started = [];

  await runWithConcurrency(
    items,
    3,
    (item) => companyConcurrencyKey(item),
    async (item) => {
      started.push(item.id);
      activeTotal += 1;
      maxTotal = Math.max(maxTotal, activeTotal);
      const count = (activeByCompany.get(item.company) || 0) + 1;
      activeByCompany.set(item.company, count);
      maxPerCompany = Math.max(maxPerCompany, count);
      await new Promise((r) => setTimeout(r, 20));
      activeByCompany.set(item.company, activeByCompany.get(item.company) - 1);
      activeTotal -= 1;
    },
  );
  assert.equal(maxTotal, 3, 'Expected A1, B1, C1 to run concurrently without head-of-line blocking on A2');
  assert.equal(maxPerCompany, 1, 'Expected strict per-company serialization');
  assert.deepEqual(started.slice(0, 3), ['A1', 'B1', 'C1']);
  assert.equal(started[3], 'A2');

  // Verify shouldStop halts dispatching new items once triggered.
  let stop = false;
  const ran = [];
  await runWithConcurrency(
    [{ id: '1', company: 'C1' }, { id: '2', company: 'C2' }, { id: '3', company: 'C3' }, { id: '4', company: 'C4' }],
    2,
    (item) => companyConcurrencyKey(item),
    async (item) => {
      ran.push(item.id);
      stop = true;
      await new Promise((r) => setTimeout(r, 10));
    },
    () => stop,
  );
  assert.deepEqual(ran, ['1', '2']);

  // Verify NaN concurrency falls back to serial (1) and executes all items without dropping them.
  const nanRan = [];
  await runWithConcurrency(
    [{ id: 'n1', company: 'C1' }, { id: 'n2', company: 'C2' }],
    Number.NaN,
    (item) => companyConcurrencyKey(item),
    async (item) => {
      nanRan.push(item.id);
    },
  );
  assert.deepEqual(nanRan, ['n1', 'n2'], 'Expected NaN concurrency to execute all items serially');

  // Verify worker rejecting with null rejects cleanly with null (not swallowed).
  let caughtNull = false;
  let caughtValue = Symbol('unset');
  try {
    await runWithConcurrency(
      [{ id: 'x1', company: 'C1' }],
      2,
      (item) => companyConcurrencyKey(item),
      async () => Promise.reject(null),
    );
  } catch (err) {
    caughtNull = true;
    caughtValue = err;
  }
  assert.equal(caughtNull, true, 'Expected worker rejection with null to reject');
  assert.equal(caughtValue, null, 'Expected rejected value to be null');

  // Verify keyOf throwing on a subsequent dispatch rejects cleanly without hanging.
  let keyCalls = 0;
  let keyErrCaught = null;
  try {
    await runWithConcurrency(
      [{ id: 'k1', company: 'C1' }, { id: 'k2', company: 'C2' }],
      1,
      (item) => {
        keyCalls += 1;
        if (keyCalls > 2) throw new Error('keyOf-boom');
        return companyConcurrencyKey(item);
      },
      async () => {
        await new Promise((r) => setTimeout(r, 5));
      },
    );
  } catch (err) {
    keyErrCaught = err;
  }
  assert.ok(keyErrCaught instanceof Error && keyErrCaught.message === 'keyOf-boom', 'Expected throwing keyOf on subsequent dispatch to reject cleanly');

  console.log('PASS: bulk eligibility, immutable approval binding, field display and concurrency checks');
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
