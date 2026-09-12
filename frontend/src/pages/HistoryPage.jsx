import { Link } from 'react-router-dom';

/* Страница осталась заглушкой, но больше не тупиком: история клипов теперь
   живёт вкладкой в профиле, и отсюда на неё есть ссылка. Маршрут /history
   сохранён — на него ссылается шапка, и ломать адрес ради переезда вкладки не
   стоит. */
export default function HistoryPage() {
  return (
    <div className="shell" style={{ paddingTop: 'var(--s7)', paddingBottom: 'var(--s8)' }}>
      <h1>История прогонов</h1>
      <p className="lede" style={{ marginTop: 'var(--s3)' }}>
        Полная история по всем прогонам этой машины ещё готовится. Клипы, нарезанные
        под вашим аккаунтом, уже собраны в профиле.
      </p>
      <p style={{ marginTop: 'var(--s5)' }}>
        <Link className="btn" to="/profile?tab=history">Открыть историю клипов</Link>
      </p>
    </div>
  );
}
