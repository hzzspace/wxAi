import { Navigate, Route, Routes } from 'react-router-dom';
import AppLayout from './components/AppLayout';
import Dashboard from './pages/Dashboard';
import Logs from './pages/Logs';
import Groups from './pages/Groups';
import Workflow from './pages/Workflow';
import Calibration from './pages/Calibration';
import Devices from './pages/Devices';
import IosBridge from './pages/IosBridge';
import Inspect from './pages/Inspect';
import Risk from './pages/Risk';
import Settings from './pages/Settings';

export default function App() {
  return (
    <Routes>
      <Route element={<AppLayout />}>
        <Route path="/" element={<Navigate to="/dashboard" replace />} />
        <Route path="/dashboard" element={<Dashboard />} />
        <Route path="/logs" element={<Logs />} />
        <Route path="/groups" element={<Groups />} />
        <Route path="/workflow" element={<Workflow />} />
        <Route path="/calibration" element={<Calibration />} />
        <Route path="/devices" element={<Devices />} />
        <Route path="/ios" element={<IosBridge />} />
        <Route path="/inspect" element={<Inspect />} />
        <Route path="/risk" element={<Risk />} />
        <Route path="/settings" element={<Settings />} />
        <Route path="*" element={<Navigate to="/dashboard" replace />} />
      </Route>
    </Routes>
  );
}
