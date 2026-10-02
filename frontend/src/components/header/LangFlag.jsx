/* Флаги языков интерфейса.

   Нарисованы, а не взяты эмодзи: на Windows системный шрифт не имеет цветных
   флагов и подставляет буквенные пары вместо картинки. SVG заодно ложится в
   ту же плоскую графику, что и вся страница. Раньше жили строками HTML в
   legacy.js, а затем в langSelect.js; теперь переключатель — React, и флаги
   стали разметкой. Список языков — в langs.js. */

const FLAGS = {
  en: (
    <>
      <rect width="20" height="14" fill="#012169" />
      <path d="M0 0l20 14M20 0L0 14" stroke="#fff" strokeWidth="3" />
      <path d="M0 0l20 14M20 0L0 14" stroke="#c8102e" strokeWidth="1.4" />
      <path d="M10 0v14M0 7h20" stroke="#fff" strokeWidth="4.4" />
      <path d="M10 0v14M0 7h20" stroke="#c8102e" strokeWidth="2.4" />
    </>
  ),
  de: (
    <>
      <rect width="20" height="4.67" fill="#111" />
      <rect y="4.67" width="20" height="4.66" fill="#dd0000" />
      <rect y="9.33" width="20" height="4.67" fill="#ffce00" />
    </>
  ),
  es: (
    <>
      <rect width="20" height="3.5" fill="#aa151b" />
      <rect y="3.5" width="20" height="7" fill="#f1bf00" />
      <rect y="10.5" width="20" height="3.5" fill="#aa151b" />
    </>
  ),
  fr: (
    <>
      <rect width="6.67" height="14" fill="#002395" />
      <rect x="6.67" width="6.66" height="14" fill="#fff" />
      <rect x="13.33" width="6.67" height="14" fill="#ed2939" />
    </>
  ),
  pl: (
    <>
      <rect width="20" height="7" fill="#fff" />
      <rect y="7" width="20" height="7" fill="#dc143c" />
    </>
  ),
  ru: (
    <>
      <rect width="20" height="4.67" fill="#fff" />
      <rect y="4.67" width="20" height="4.66" fill="#0039a6" />
      <rect y="9.33" width="20" height="4.67" fill="#d52b1e" />
    </>
  ),
  uk: (
    <>
      <rect width="20" height="7" fill="#0057b7" />
      <rect y="7" width="20" height="7" fill="#ffd700" />
    </>
  ),
};

export default function LangFlag({ code }) {
  return (
    <svg className="flag" width="20" height="14" viewBox="0 0 20 14" aria-hidden="true">
      {FLAGS[code] || FLAGS.ru}
      <rect x=".5" y=".5" width="19" height="13" fill="none" stroke="rgba(244,241,234,.3)" />
    </svg>
  );
}
