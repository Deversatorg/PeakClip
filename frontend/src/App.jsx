import { BrowserRouter, Routes, Route } from 'react-router-dom';
import Layout from './components/Layout';
import LandingPage from './pages/LandingPage';
import HistoryPage from './pages/HistoryPage';
import Login from './pages/Login';
import TrainingPage from './pages/TrainingPage';
import ComparePage from './pages/ComparePage';

function App() {
  return (
    <BrowserRouter>
      <Routes>
        <Route path="/login" element={<Login />} />
        <Route path="/" element={<Layout />}>
          <Route index element={<LandingPage />} />
          <Route path="history" element={<HistoryPage />} />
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
