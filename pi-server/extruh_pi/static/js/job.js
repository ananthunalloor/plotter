/* The draw speed and the speed limit of a job. The page sends them when the job starts. */
(() => {
  const PI = (window.PI = window.PI || {});
  // The same limits as the server (extruh_pi/config.py).
  const SPEED_MIN = 10;
  const SPEED_MAX = 200;
  const LIMIT_MIN = 100;
  const LIMIT_MAX = 20000;
  const KEY = "extruh.job"; // The browser keeps the values for the next visit.

  const speedInput = () => document.getElementById("job-speed");
  const limitInput = () => document.getElementById("job-limit");

  // A whole number from an input field. NaN if it is empty or not a whole number.
  function whole(input) {
    const text = input.value.trim();
    const number = text === "" ? NaN : Number(text);
    return Number.isInteger(number) ? number : NaN;
  }

  // The values of the two fields. Return { speed, limit } or { error } with a message.
  function read() {
    const speed = whole(speedInput());
    const limit = whole(limitInput());
    if (!(speed >= SPEED_MIN && speed <= SPEED_MAX)) {
      return { error: `The speed must be a whole number from ${SPEED_MIN} to ${SPEED_MAX} (%).` };
    }
    if (!(limit === 0 || (limit >= LIMIT_MIN && limit <= LIMIT_MAX))) {
      return { error: `The limit must be 0 (off) or a whole number from ${LIMIT_MIN} to ${LIMIT_MAX} (mm/min).` };
    }
    return { speed, limit };
  }

  function showHint() {
    const hint = document.getElementById("job-hint");
    const values = read();
    hint.className = "mb-2 text-xs " + (values.error ? "text-orange" : "text-dim");
    if (values.error) {
      hint.textContent = values.error;
    } else if (values.speed === 100 && values.limit === 0) {
      hint.textContent = "The job uses the speed in the file.";
    } else {
      const cap = values.limit > 0 ? `, never faster than ${values.limit} mm/min` : "";
      hint.textContent = `Drawing moves at ${values.speed} % of the speed in the file${cap}. Travel moves keep their speed.`;
    }
  }

  function save() {
    try {
      localStorage.setItem(KEY, JSON.stringify({ speed: speedInput().value, limit: limitInput().value }));
    } catch (_) {
      /* No storage (private window): the values are not kept. */
    }
  }

  function restore() {
    try {
      const saved = JSON.parse(localStorage.getItem(KEY) || "{}");
      if (typeof saved.speed === "string") speedInput().value = saved.speed;
      if (typeof saved.limit === "string") limitInput().value = saved.limit;
    } catch (_) {
      /* Nothing saved, or no storage. The fields keep their default. */
    }
  }

  PI.job = {
    // The body of the start request. Throw an Error with a message if a field is not good.
    options() {
      const values = read();
      if (values.error) throw new Error(values.error);
      return values;
    },

    // The server uses the values from the start of a job. A change during a job does nothing.
    setBusy(busy) {
      speedInput().disabled = busy;
      limitInput().disabled = busy;
    },
  };

  restore();
  showHint();
  for (const input of [speedInput(), limitInput()]) {
    input.addEventListener("input", () => {
      showHint();
      save();
    });
  }
})();
