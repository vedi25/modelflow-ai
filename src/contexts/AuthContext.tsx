import React, { createContext, useContext, useEffect, useRef, useState } from 'react';
import {
  onAuthStateChanged,
  signInWithPopup,
  signInWithEmailAndPassword,
  createUserWithEmailAndPassword,
  sendPasswordResetEmail,
  signOut,
  updateProfile,
  type User,
} from 'firebase/auth';
import { auth, googleProvider } from '../lib/firebase';
import { getUserProfile, upsertUserProfile } from '../services/firestoreService';
import type { UserProfile } from '../types/modelflow';
import { useTheme } from './ThemeContext';

interface AuthContextValue {
  user: User | null;
  profile: UserProfile | null;
  authReady: boolean;
  signInWithGoogle: () => Promise<void>;
  signInEmail: (email: string, password: string) => Promise<void>;
  registerEmail: (email: string, password: string, displayName: string) => Promise<void>;
  resetPassword: (email: string) => Promise<void>;
  logout: () => Promise<void>;
  saveProfile: (updates: { displayName: string; bio: string; theme: 'dark' | 'light' }) => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  const [profile, setProfile] = useState<UserProfile | null>(null);
  const [authReady, setAuthReady] = useState(false);
  const { setTheme } = useTheme();
  const registeringRef = useRef(false);

  useEffect(() => {
    const unsub = onAuthStateChanged(auth, async (nextUser) => {
      setUser(nextUser);
      if (nextUser) {
        if (registeringRef.current) {
          setAuthReady(true);
          return;
        }
        try {
          let existing = await getUserProfile(nextUser.uid);
          if (!existing) {
            existing = await upsertUserProfile({
              uid: nextUser.uid,
              email: nextUser.email || 'user@example.com',
              displayName: (nextUser.displayName || nextUser.email?.split('@')[0] || 'Developer').slice(0, 80),
              photoURL: nextUser.photoURL || '',
              bio: 'Building ML demos with ModelFlow AI.',
              theme: document.documentElement.classList.contains('dark') ? 'dark' : 'light',
            });
          } else if (existing.theme === 'dark' || existing.theme === 'light') {
            setTheme(existing.theme);
          }
          setProfile(existing);
        } catch {
          // Keep auth usable even if profile doc fetch encounters transient issues
          setProfile(null);
        }
      } else {
        setProfile(null);
      }
      setAuthReady(true);
    });
    return unsub;
  }, [setTheme]);

  const signInWithGoogle = async () => {
    await signInWithPopup(auth, googleProvider);
  };

  const signInEmail = async (email: string, password: string) => {
    await signInWithEmailAndPassword(auth, email.trim(), password);
  };

  const registerEmail = async (email: string, password: string, displayName: string) => {
    registeringRef.current = true;
    try {
      const cred = await createUserWithEmailAndPassword(auth, email.trim(), password);
      const safeName = displayName.trim().slice(0, 80) || email.split('@')[0] || 'Developer';
      await updateProfile(cred.user, { displayName: safeName });
      const created = await upsertUserProfile({
        uid: cred.user.uid,
        email: cred.user.email || email.trim(),
        displayName: safeName,
        photoURL: '',
        bio: 'Building ML demos with ModelFlow AI.',
        theme: document.documentElement.classList.contains('dark') ? 'dark' : 'light',
      });
      setProfile(created);
    } finally {
      registeringRef.current = false;
    }
  };

  const resetPassword = async (email: string) => {
    await sendPasswordResetEmail(auth, email.trim());
  };

  const logout = async () => {
    await signOut(auth);
  };

  const saveProfile = async (updates: { displayName: string; bio: string; theme: 'dark' | 'light' }) => {
    if (!user) return;
    const updated = await upsertUserProfile(
      {
        uid: user.uid,
        email: user.email || profile?.email || 'user@example.com',
        displayName: updates.displayName.trim().slice(0, 80) || 'Developer',
        photoURL: user.photoURL || profile?.photoURL || '',
        bio: updates.bio.trim().slice(0, 400),
        theme: updates.theme,
      },
      Boolean(profile)
    );
    await updateProfile(user, { displayName: updated.displayName });
    setTheme(updated.theme);
    setProfile(updated);
  };

  return (
    <AuthContext.Provider
      value={{
        user,
        profile,
        authReady,
        signInWithGoogle,
        signInEmail,
        registerEmail,
        resetPassword,
        logout,
        saveProfile,
      }}
    >
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth() {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error('useAuth must be used inside AuthProvider');
  return ctx;
}
