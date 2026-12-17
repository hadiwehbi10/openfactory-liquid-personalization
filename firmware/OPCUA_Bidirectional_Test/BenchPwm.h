#pragma once
#include <stdint.h>

// Unloaded instrument test only. No safety integrity or motion feedback.
// A ready word contains a changing ticket in the upper bits and zero duty.
// Start consumes a matching ticket. Duplicate writes never extend the pulse.
// Zero always requests cancellation. The MCU loop owns time and outputs.
class BenchPwm {
 public:
  enum : uint32_t { ticketMs = 2000, burstMs = 2000, limitPercent = 100 };
  enum class Change { none, off, pulse };

  uint32_t status() const { return fault_ ? 0 : ticket_ | duty_; }
  uint32_t pulseUs(uint32_t period) const {
    return static_cast<uint32_t>((static_cast<uint64_t>(period) * duty_ + 50) / 100);
  }
  void begin(uint32_t now, uint32_t seed) {
    if (started_) return;
    started_ = true;
    fault_ = false;
    ticket_ = seed & 0x7fffff80u;
    rotate(now);
  }
  void fault() { started_ = fault_ = true; duty_ = 0; }
  Change step(uint32_t now, bool received, uint32_t word) {
    if (fault_) return Change::none;
    const uint32_t elapsed = now - since_;
    if ((received && !word) || (duty_ && elapsed >= burstMs)) {
      rotate(now);
      return Change::off;
    }
    if (duty_) return Change::none;
    if (elapsed >= ticketMs) {
      rotate(now);
      return Change::none;
    }
    if (!received || (word & ~127u) != ticket_) return Change::none;
    const uint32_t percent = word & 127u;
    if (!percent || percent > limitPercent) return Change::none;
    duty_ = percent;
    since_ = now;
    return Change::pulse;
  }

 private:
  void rotate(uint32_t now) {
    duty_ = 0;
    ticket_ = (ticket_ + 128u) & 0x7fffff80u;
    if (!ticket_) ticket_ = 128;
    since_ = now;
  }
  bool started_ = false, fault_ = true;
  uint32_t ticket_ = 0, duty_ = 0, since_ = 0;
};
