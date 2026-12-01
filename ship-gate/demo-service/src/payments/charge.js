"use strict";

function quote(amount, currency) {
  if (!Number.isFinite(amount) || amount < 0) {
    throw new Error("amount must be a non-negative number");
  }
  if (currency !== "INR" && currency !== "USD") {
    throw new Error("currency must be INR or USD");
  }
  return { amount, currency, fee: Math.round(amount * 0.02) };
}

if (require.main === module) {
  const sample = quote(1250, "INR");
  if (sample.fee !== 25) {
    throw new Error("fee mismatch");
  }
  console.log("demo-payments quote ok");
}

module.exports = { quote };
