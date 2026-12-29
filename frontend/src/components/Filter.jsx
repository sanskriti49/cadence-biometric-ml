export default function Filter({ legend, options, value, onChange, className = "" }) {
  return (
    <fieldset className={"activity-filter " + className}>
      <legend>{legend}</legend>

      <div>
        {options.map(([key, label]) => (
          <button key={key} type="button" aria-pressed={key === value} onClick={() => onChange(key)}>
            {label}
          </button>

        ))}
      </div>

    </fieldset>

  );
}
