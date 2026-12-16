"""Порядок реєстрації важливий: form першим (перехоплює команди посеред анкети),
broadcast другим (його майстер має сам побачити кнопку меню й вийти, інакше її
забирають start/teams, а майстер лишається відкритим), fallback — останнім."""

from app.routers import admin, archive, broadcast, fallback, form, game, start, teams

routers = [
    form.router,
    broadcast.router,
    start.router,
    teams.router,
    game.router,
    archive.router,
    admin.router,
    fallback.router,
]
