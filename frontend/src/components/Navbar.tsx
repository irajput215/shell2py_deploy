import React from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { useAuth } from '../hooks/useAuth';
import { LogOut, Sun, Moon } from 'lucide-react';

export const Navbar: React.FC = () => {
  const { user, logout } = useAuth();
  const navigate = useNavigate();

  const handleLogout = () => {
    logout();
    navigate('/login');
  };

  const toggleTheme = () => {
    document.documentElement.classList.toggle('light');
  };

  return (
    <nav className="h-16 border-b border-border bg-card flex items-center justify-between px-6">
      <div className="flex items-center gap-4">
        <Link to="/" className="text-xl font-bold text-primary flex items-center gap-2">
          <span className="bg-primary text-white px-2 py-1 rounded text-sm">#_</span>
          Sharpie Web
        </Link>
      </div>

      <div className="flex items-center gap-6">
        <button onClick={toggleTheme} className="text-gray-400 hover:text-foreground">
          <Sun size={20} className="hidden dark:block" />
          <Moon size={20} className="block dark:hidden" />
        </button>

        {user ? (
          <div className="flex items-center gap-4">
            <span className="text-sm text-gray-400">{user.email}</span>
            <button 
              onClick={handleLogout}
              className="flex items-center gap-1 text-sm text-red-400 hover:text-red-300"
            >
              <LogOut size={16} /> Logout
            </button>
          </div>
        ) : (
          <div className="flex items-center gap-4 text-sm font-medium">
            <Link to="/login" className="text-foreground hover:text-primary">Log in</Link>
            <Link to="/register" className="bg-primary text-white px-4 py-2 rounded hover:bg-primary-hover">Sign up</Link>
          </div>
        )}
      </div>
    </nav>
  );
};
