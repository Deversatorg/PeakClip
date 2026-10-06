/* Схлопываемая обёртка для удаляемого: нарезки, клипа, дня, блока.

   Пока идут секунды «Отменить», удаляемое стоит в разметке и схлопывается по
   CSS (grid-template-rows 1fr → 0fr) — соседи подтягиваются плавно, а не
   прыгают на освободившееся место. «Отменить» снимает пометку, и оно так же
   плавно раскрывается обратно. Схлопнутое убрано из обхода клавишей Tab и из
   дерева доступности (inert): для человека оно уже удалено.

   Зазор между соседями (gap родителя) схлопнутое гасит отрицательным
   отступом — см. .prof__fold в ProfilePage.css и переменную --fold-gap. */
export default function Fold({ gone = false, as: Tag = 'div', className = '', children, ...rest }) {
  return (
    <Tag className={'prof__fold' + (className ? ' ' + className : '')}
         data-gone={gone ? 'true' : 'false'} inert={gone} {...rest}>
      <div className="prof__foldin">{children}</div>
    </Tag>
  );
}
