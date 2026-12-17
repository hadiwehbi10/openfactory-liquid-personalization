// Run with c++ -std=c++14 tests/test_bench_pwm.cpp -o /tmp/test_pwm && /tmp/test_pwm
#include "../firmware/OPCUA_Bidirectional_Test/BenchPwm.h"
#include <cassert>
int main() {
  using Change = BenchPwm::Change;
  BenchPwm g;
  assert(!g.status());
  assert(g.step(1, true, 133) == Change::none);
  g.begin(5, 123456);
  const auto ready = g.status();
  assert(ready && !(ready & 127));
  assert(g.step(10, true, ready | 101) == Change::none);
  assert(g.step(11, true, ready | 40) == Change::pulse);
  assert(g.pulseUs(1000) == 400);
  assert(g.pulseUs(2040) == 816);
  assert(g.step(2000, true, ready | 40) == Change::none);
  assert(g.step(2011, false, 0) == Change::off);
  assert(g.pulseUs(1000) == 0 && ready != g.status());
  assert(g.step(2012, true, ready | 40) == Change::none);
  auto fresh = g.status();
  assert(g.step(4011, true, fresh | 55) == Change::none);
  assert(g.status() != fresh);
  assert(g.step(4012, true, g.status() | 20) == Change::pulse);
  assert(g.step(4013, true, 0) == Change::off);
  assert(g.pulseUs(1000) == 0);
  g.fault();
  g.begin(5000, 12);
  assert(!g.status());
  BenchPwm wrap;
  wrap.begin(UINT32_MAX - 100, 1);
  assert(wrap.step(UINT32_MAX - 99, true, wrap.status() | 30) == Change::pulse);
  assert(wrap.step(1900, false, 0) == Change::off);
}
