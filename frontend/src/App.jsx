import { BrowserRouter, Routes, Route, Navigate } from 'react-router-dom';
import Layout from './components/Layout';
import LandingPage from './pages/LandingPage';
import HistoryPage from './pages/HistoryPage';
import ProfilePage from './pages/ProfilePage';
import TrainingPage from './pages/TrainingPage';
import ComparePage from './pages/ComparePage';
import VerifyEmailPage from './pages/VerifyEmailPage';
import ResetPasswordPage from './pages/ResetPasswordPage';
import { useLab } from './useLab';
import { useDevMode } from './useDevMode';
import { HealthProvider } from './features/run/HealthProvider';
import { PlatformProvider } from './features/run/PlatformProvider';

/* /login и /signup показывают главную с открытым окном входа (его держит
   Layout). Отдельной страницы входа нет намеренно: она была заглушкой, которая
   ничего не делала, а у окна теперь есть адрес, которым можно поделиться.

   Обучение и сравнение — инструменты разработки. В публичной сборке сервера
   их маршрутов нет (PEAKCLIP_LAB), поэтому и страниц здесь нет: по прямой
   ссылке человек попадёт на главную, а не на экран, которому некуда ходить.
   Пока сервер не ответил (lab === null), не рисуем ничего: увести человека с
   /training раньше ответа значило бы выкидывать разработчика с его же
   страницы при каждом обновлении.

   Кроме лаборатории на сервере нужен ещё режим разработчика: ссылки на эти
   страницы видны только в нём, и прямой адрес не должен быть обходным путём. */
function AppRoutes() {
  const lab = useLab();
  const dev = useDevMode();
  const labPage = (page) => (lab === null ? null
    : lab && dev ? page : <Navigate to="/" replace />);

  return (
    <BrowserRouter>
      <Routes>
        <Route path="/" element={<Layout />}>
          <Route index element={<LandingPage />} />
          <Route path="login" element={<LandingPage />} />
          <Route path="signup" element={<LandingPage />} />
          <Route path="history" element={<HistoryPage />} />
          <Route path="profile" element={<ProfilePage />} />
          {/* Куда ведут ссылки из писем: подтверждение адреса и сброс пароля. */}
          <Route path="verify-email" element={<VerifyEmailPage />} />
          <Route path="reset-password" element={<ResetPasswordPage />} />
          <Route path="reset-password/complete" element={<ResetPasswordPage complete />} />
        </Route>
        <Route path="/training" element={labPage(<TrainingPage />)} />
        <Route path="/training.html" element={labPage(<TrainingPage />)} />
        <Route path="/compare" element={labPage(<ComparePage />)} />
        <Route path="/comparison.html" element={labPage(<ComparePage />)} />
      </Routes>
    </BrowserRouter>
  );
}

function App() {
  return <HealthProvider><PlatformProvider><AppRoutes /></PlatformProvider></HealthProvider>;
}

export default App;
