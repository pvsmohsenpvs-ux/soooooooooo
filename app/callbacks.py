from aiogram.filters.callback_data import CallbackData


class Menu(CallbackData, prefix="m"):
    a: str          # action
    c: int = 0      # chat id
    p: int = 0      # page
    u: int = 0      # user id / assignment id
    v: str = ""     # value


class Cap(CallbackData, prefix="cap"):
    u: int


class CapOk(CallbackData, prefix="capok"):
    c: int          # گروهی که کاربر برای ورود به آن باید تأیید کند


class AiMenu(CallbackData, prefix="ai"):
    u: int          # کاربری که منو را باز کرده (فقط او می‌تواند منو را ببندد)
    a: str          # iq | gay | fem | me | board | rules | bans | roles | help | close | home | c_t | c_g | c_p | c_r | coin | coin_h | coin_t | ttt_u | c_ttt | c_tb | tb_e | tb_n | tb_h | tb_i | ttt | coins | fal | ft<شمارهٔ غزل> | c_s | s_t | s_n | s_w
