import { configureStore } from "@reduxjs/toolkit";
import { useDispatch, useSelector, type TypedUseSelectorHook } from "react-redux";
import { TOKEN_KEY, setUnauthorizedHandler } from "../api/client";
import documents from "./documentsSlice";

export const store = configureStore({ reducer: { documents } });

setUnauthorizedHandler(() => {
  localStorage.removeItem(TOKEN_KEY);
  // Auth is not implemented yet; this is where a redirect to /login will go.
  console.warn("401 from API: token cleared");
});

export type RootState = ReturnType<typeof store.getState>;
export type AppDispatch = typeof store.dispatch;
export const useAppDispatch: () => AppDispatch = useDispatch;
export const useAppSelector: TypedUseSelectorHook<RootState> = useSelector;
