import { BrowserRouter, Routes, Route } from 'react-router-dom';
import Layout from './components/Layout';
import LandingPage from './pages/LandingPage';
import HistoryPage from './pages/HistoryPage';
import ProfilePage from './pages/ProfilePage';
import TrainingPage from './pages/TrainingPage';
import ComparePage from './pages/ComparePage';

/* /login и /signup показывают главную с открытым окном входа (его держит
   Layout). Отдельной страницы входа нет намеренно: она была заглушкой, которая
   ничего не делала, а у окна теперь есть адрес, которым можно поделиться. */
function App() {
  return (
    <BrowserRouter>
      <Routes>
        <Route path="/" element={<Layout />}>
          <Route index element={<LandingPage />} />
          <Route path="login" element={<LandingPage />} />
          <Route path="signup" element={<LandingPage />} />
          <Route path="history" element={<HistoryPage />} />
          <Route path="profile" element={<ProfilePage />} />
        </Route>
        <Route path="/training" element={<TrainingPage />} />
        <Route path="/training.html" element={<TrainingPage />} />
        <Route path="/compare" element={<ComparePage />} />
        <Route path="/comparison.html" element={<ComparePage />} />
      </Routes>
    </BrowserRouter>
  );
}

export default App;
