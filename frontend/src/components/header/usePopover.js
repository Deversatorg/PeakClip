import { useCallback, useEffect, useRef, useState } from 'react';

/* Всплывающее меню шапки: «язык и режим» и меню аккаунта ведут себя одинаково
   — две соседние кнопки одной полосы, работающие по-разному, читались бы как
   недоделка.

   Что здесь общего:
     * закрытие по клику мимо и по Esc, после Esc фокус — обратно на кнопку;
     * открытие с клавиатуры (Enter, пробел, стрелка вниз) сразу ведёт фокус
       внутрь — на отмеченный пункт или на первый; открытие мышью фокус не
       двигает, иначе поверх выделенного пункта висела бы лишняя рамка;
     * стрелки, Home и End ходят по пунктам меню (всё с role="menuitem*"),
       Tab закрывает меню и пускает фокус дальше по странице. */

const ITEMS = '[role^="menuitem"]:not([disabled])';

export function usePopover() {
  const [open, setOpen] = useState(false);
  const boxRef = useRef(null);
  const buttonRef = useRef(null);
  const menuRef = useRef(null);
  const byKey = useRef(false);

  const close = useCallback((returnFocus = false) => {
    setOpen(false);
    if (returnFocus && buttonRef.current) buttonRef.current.focus();
  }, []);

  useEffect(() => {
    if (!open) return undefined;
    const onAway = (event) => {
      if (boxRef.current && !boxRef.current.contains(event.target)) setOpen(false);
    };
    const onKey = (event) => { if (event.key === 'Escape') close(true); };
    document.addEventListener('mousedown', onAway);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', onAway);
      document.removeEventListener('keydown', onKey);
    };
  }, [open, close]);

  // Меню только что открылось с клавиатуры — фокус на отмеченный пункт.
  useEffect(() => {
    if (!open || !byKey.current || !menuRef.current) return;
    byKey.current = false;
    const items = [...menuRef.current.querySelectorAll(ITEMS)];
    const current = items.find((item) => item.getAttribute('aria-checked') === 'true');
    (current || items[0])?.focus();
  }, [open]);

  const buttonProps = {
    ref: buttonRef,
    'aria-haspopup': 'menu',
    'aria-expanded': open,
    onClick: () => setOpen((on) => !on),
    onKeyDown: (event) => {
      if (event.key === 'Enter' || event.key === ' ') byKey.current = true;
      if (event.key === 'ArrowDown') {
        event.preventDefault();
        byKey.current = true;
        setOpen(true);
      }
    },
  };

  const menuProps = {
    ref: menuRef,
    role: 'menu',
    onKeyDown: (event) => {
      const items = [...menuRef.current.querySelectorAll(ITEMS)];
      const at = items.indexOf(document.activeElement);
      let next = null;
      if (event.key === 'ArrowDown') next = items[(at + 1) % items.length];
      else if (event.key === 'ArrowUp') next = items[(at - 1 + items.length) % items.length];
      else if (event.key === 'Home') next = items[0];
      else if (event.key === 'End') next = items[items.length - 1];
      else if (event.key === 'Tab') setOpen(false);
      if (next) {
        event.preventDefault();
        next.focus();
      }
    },
  };

  return { open, close, boxRef, buttonProps, menuProps };
}
