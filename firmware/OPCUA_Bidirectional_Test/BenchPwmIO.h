#pragma once
#include "BenchPwm.h"

// Scope bench only, with motor and driver disconnected. No default pin or
// frequency. Do not enable on an attached machine. Requires one expansion.
static_assert(BENCH_PWM_PORT == 3 || BENCH_PWM_PORT == 4, "Unknown PWM port");
static_assert(BENCH_PWM_PERIOD_US >= 100 && BENCH_PWM_PERIOD_US <= 100000,
              "Period outside the scope test range");
namespace scope_pwm {
static BenchPwm guard;
static std::atomic<uint32_t> pending{UINT32_MAX}, reported{0}, seed{0};
static const int activePin = BENCH_PWM_PORT == 3 ? OA_PWM_CH_2 : OA_PWM_CH_3;
static const int idlePin = BENCH_PWM_PORT == 3 ? OA_PWM_CH_3 : OA_PWM_CH_2;
static const uint32_t period = BENCH_PWM_PERIOD_US;
static bool initialized = false;

static void receive(UA_Server *, const UA_NodeId *, void *, const UA_NodeId *,
                    void *, const UA_NumericRange *range, const UA_DataValue *data) {
  if (range || !data || !data->hasValue ||
      !UA_Variant_hasScalarType(&data->value, &UA_TYPES[UA_TYPES_UINT32])) return;
  uint32_t word = *static_cast<const UA_UInt32 *>(data->value.data);
  if (!word) pending.store(0); // Stop takes priority over any pending start.
  else {
    uint32_t empty = UINT32_MAX;
    pending.compare_exchange_strong(empty, word);
  }
}

static void publish(UA_Server *server, void *) {
  UA_UInt32 status = reported.load();
  UA_Variant value;
  UA_Variant_init(&value);
  UA_Variant_setScalar(&value, &status, &UA_TYPES[UA_TYPES_UINT32]);
  UA_Server_writeValue(server, UA_NODEID_NUMERIC(1, 61002), value);
}

static bool install(UA_Server *server) {
  char request[] = "ConveyorBenchRequest", status[] = "ConveyorBenchStatus";
  for (int index = 0; index < 2; ++index) {
    char *name = index ? status : request;
    UA_UInt32 zero = 0;
    UA_VariableAttributes attr = UA_VariableAttributes_default;
    attr.displayName = UA_LOCALIZEDTEXT((char *)"en-US", name);
    attr.dataType = UA_TYPES[UA_TYPES_UINT32].typeId;
    attr.valueRank = UA_VALUERANK_SCALAR;
    UA_Variant_setScalar(&attr.value, &zero, &UA_TYPES[UA_TYPES_UINT32]);
    attr.accessLevel = UA_ACCESSLEVELMASK_READ | (index ? 0 : UA_ACCESSLEVELMASK_WRITE);
    if (UA_Server_addVariableNode(server, UA_NODEID_NUMERIC(1, 61001 + index),
        UA_NODEID_NUMERIC(0, UA_NS0ID_OBJECTSFOLDER), UA_NODEID_NUMERIC(0, UA_NS0ID_ORGANIZES),
        UA_QUALIFIEDNAME(1, name), UA_NODEID_NUMERIC(0, UA_NS0ID_BASEDATAVARIABLETYPE),
        attr, nullptr, nullptr) != UA_STATUSCODE_GOOD) return false;
  }
  UA_ValueCallback cb{};
  cb.onWrite = receive;
  if (UA_Server_setVariableNode_valueCallback(server, UA_NODEID_NUMERIC(1, 61001), cb)
      != UA_STATUSCODE_GOOD) return false;
  if (UA_Server_addRepeatedCallback(server, publish, nullptr, 100.0, nullptr)
      != UA_STATUSCODE_GOOD) return false;
  // Rotating freshness tickets are not credentials. Use an isolated network.
  seed.store(UA_UInt32_random() | 1u);
  return true;
}

static bool setBoth(AnalogExpansion &board, uint32_t high) {
  board.setPwm(idlePin, period, 0);
  if (board.getPwmPulse(idlePin) != 0) return false;
  board.setPwm(activePin, period, high);
  return board.getPwmPeriod(activePin) == period && board.getPwmPulse(activePin) == high;
}

static void tick(uint32_t now) {
  if (OptaController.getExpansionNum() != 1 ||
      OptaController.getExpansionType(0) != EXPANSION_OPTA_ANALOG ||
      !OptaController.getExpansionPtr(0)) {
    if (initialized) guard.fault();
    reported.store(0);
    return;
  }
  auto &board = *reinterpret_cast<AnalogExpansion *>(OptaController.getExpansionPtr(0));
  if (!initialized) {
    board.setPwm(activePin, period, 0);
    if (!setBoth(board, 0)) guard.fault();
    if (!seed.load()) return;
    pending.store(UINT32_MAX);
    guard.begin(now, seed.load());
    initialized = true;
  }
  const auto word = pending.exchange(UINT32_MAX);
  auto change = guard.step(now, word != UINT32_MAX, word);
  if (change != BenchPwm::Change::none && !setBoth(board, guard.pulseUs(period)))
    guard.fault();
  if (!guard.status()) {
    board.setPwm(activePin, period, 0);
    board.setPwm(idlePin, period, 0);
  }
  reported.store(guard.status());
}
} // namespace scope_pwm
