"""File d'attente des réponses.

Sur une machine sans carte graphique, rédiger plusieurs réponses en même temps les ralentit toutes.
On en rédige donc un nombre limité à la fois (MAX_PARALLEL_ANSWERS) ; les autres questions attendent
leur tour et l'étudiant voit combien de questions passent avant la sienne.
"""
import asyncio
import itertools


class AnswerQueue:
    def __init__(self, slots: int):
        self.slots = max(1, slots)
        self.waiting: list[int] = []
        self.active: set[int] = set()
        self._tickets = itertools.count(1)
        self._event: asyncio.Event | None = None

    def _changed(self) -> None:
        if self._event is not None:
            self._event.set()
        self._event = asyncio.Event()

    def ahead(self, ticket: int) -> int:
        """Nombre de questions qui passeront avant ce ticket (0 = c'est son tour)."""
        free = self.slots - len(self.active)
        return max(0, self.waiting.index(ticket) - free + 1)

    def join(self) -> int:
        ticket = next(self._tickets)
        self.waiting.append(ticket)
        return ticket

    async def wait_turn(self, ticket: int):
        """Attend le tour du ticket ; donne la position à chaque fois qu'elle change."""
        last = None
        while True:
            ahead = self.ahead(ticket)
            if ahead == 0:
                self.waiting.remove(ticket)
                self.active.add(ticket)
                return
            if ahead != last:
                last = ahead
                yield ahead
            if self._event is None:
                self._event = asyncio.Event()
            event = self._event
            # Aucun « await » entre le calcul de la position et l'attente : pas de changement manqué.
            if self.ahead(ticket) == ahead:
                await event.wait()

    def leave(self, ticket: int) -> None:
        """Libère la place (réponse finie, arrêtée ou en erreur) ou quitte la file."""
        if ticket in self.waiting:
            self.waiting.remove(ticket)
        self.active.discard(ticket)
        self._changed()

    def snapshot(self) -> dict:
        return {"slots": self.slots, "active": len(self.active), "waiting": len(self.waiting)}
