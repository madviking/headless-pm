const number = new Intl.NumberFormat('en-US');

export function decimalMicrounits(amount: bigint) {
  const digits = amount.toString().padStart(7, '0');
  const fraction = digits.slice(-6).replace(/0+$/, '');
  return number.format(BigInt(digits.slice(0, -6))) + (fraction ? `.${fraction}` : '');
}

export function elapsed(amount: bigint) {
  const minute = BigInt(60_000_000);
  const hours = amount / (BigInt(60) * minute);
  const minutes = amount / minute % BigInt(60);
  return [hours ? `${number.format(hours)} h` : '', minutes ? `${minutes} min` : '',
    `${decimalMicrounits(amount % minute)} s`].filter(Boolean).join(' ');
}
